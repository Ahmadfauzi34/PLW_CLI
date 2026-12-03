"""Regression tests for Signal-Android & libsignal Kotlin/Rust calibration (v1)."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from core.shared_graph import _build_kotlin_index, _is_test_file, build_shared_graph
from core.simplification.adjudication import (
    _build_proof_surface_graph_index,
    _proof_surface,
)
from core.simplification.brace_frontend import (
    _mask_rs_noncode,
    _rs_direct_forwarding_wrapper_candidates,
    _rs_function_records,
)
from language_semantics import (
    kotlin_is_generated_import,
    kotlin_is_internal_import,
    rust_cargo_external_deps,
)


def _write(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class CalibrationSignalKtRsTests(unittest.TestCase):
    def test_kotlin_member_global_linear_scaling_and_semantics(self) -> None:
        """_build_kotlin_index builds member_index_global in O(M), not O(M^2)."""
        file_map = {}
        all_files = []
        # 250 classes x 12 members = 3,000 members: O(M^2) would do 9M inner checks.
        for i in range(250):
            fp = f"app/src/main/java/org/example/pkg{i % 20}/Type{i}.kt"
            methods = "\n".join(
                f"    fun method{j}(): Return{j} = TODO()" for j in range(12)
            )
            file_map[fp] = (
                f"package org.example.pkg{i % 20}\n"
                f"class Type{i} {{\n{methods}\n    fun shared(): SharedRet = TODO()\n}}\n"
            )
            all_files.append(fp)
        # Duplicate (Type0, shared) in another file must be excluded from member_index_global.
        dup_fp = "app/src/main/java/org/example/other/Type0Dup.kt"
        file_map[dup_fp] = (
            "package org.example.other\n"
            "class Type0 {\n    fun shared(): OtherRet = TODO()\n}\n"
        )
        all_files.append(dup_fp)

        t0 = time.perf_counter()
        idx = _build_kotlin_index(all_files, file_map)
        elapsed = time.perf_counter() - t0

        self.assertLess(elapsed, 2.5, f"O(M^2) regression detected: {elapsed:.2f}s")
        self.assertEqual(idx.member_index_global.get(("Type0", "method0")), "Return0")
        self.assertEqual(idx.member_index_global.get(("Type249", "method11")), "Return11")
        self.assertNotIn(("Type0", "shared"), idx.member_index_global)

    def test_proof_surface_precomputed_index_parity_and_scale(self) -> None:
        """Precomputed graph index matches unindexed _proof_surface exactly and scales cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nodes = [f"pkg{i % 5}/mod_{i}.rs" for i in range(200)]
            edges = []
            for i in range(200):
                edges.append((str(root / nodes[i]), str(root / nodes[(i + 1) % 200])))
                edges.append((str(root / nodes[i]), str(root / nodes[(i + 7) % 200])))
                edges.append((str(root / nodes[i]), str(root / nodes[(i + 13) % 200])))
            # Add an internal edge between two candidate owner files to verify single-counting.
            edges.append((str(root / nodes[0]), str(root / nodes[2])))
            graph = {"edges": edges}

            cand_multi = {
                "files": [nodes[0], nodes[2]],
                "members": [{"file": nodes[0], "private": False}, {"file": nodes[2], "private": True}],
            }
            unindexed = _proof_surface(cand_multi, graph, root)
            g_idx = _build_proof_surface_graph_index(graph, root)
            indexed = _proof_surface(cand_multi, graph, root, _graph_index=g_idx)
            self.assertEqual(indexed, unindexed)

            # Scoring 200 candidates using the shared index must remain sub-second.
            t0 = time.perf_counter()
            for n in nodes:
                _proof_surface({"files": [n], "members": [{"file": n, "private": True}]}, graph, root, _graph_index=g_idx)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 1.5, f"_proof_surface index scale regression: {elapsed:.2f}s")

    def test_rs_forwarding_wrapper_excludes_constructors_trait_impls_and_ffi(self) -> None:
        """Rust forwarding detector ignores PascalCase constructors, trait impls, FFI, and tests."""
        rs_source = """
pub struct Wrapper(u64);

impl Wrapper {
    pub const fn new(v: u64) -> Self {
        Self(v)
    }

    pub fn make_ok(v: u64) -> Result<u64, ()> {
        Ok(v)
    }

    pub fn make_wrapped(v: u64) -> Wrapper {
        Wrapper(v)
    }

    pub fn iter(&self) -> Iter {
        self.into_iter()
    }
}

impl From<u64> for Wrapper {
    fn from(v: u64) -> Self {
        Self(v)
    }
}

impl std::task::Wake for Wrapper {
    fn wake(self: std::sync::Arc<Self>) {
        self.wake_by_ref()
    }
}

impl<F: for<'a> Fn(&'a u8) -> u64> Wrapper<F> {
    pub fn delegate_hrtb(&self, x: u64) -> u64 {
        self.inner_call(x)
    }
}

impl<F: Fn(&u8) -> u64> MyTrait for Wrapper<F> {
    fn trait_with_arrow(&self, x: u64) -> u64 {
        self.inner_call(x)
    }
}

#[bridge_fn]
pub fn Pin_LocalHash(pin: u64) -> u64 {
    local_pin_hash(pin)
}

#[no_mangle]
pub extern "C" fn c_entry(x: u64) -> u64 {
    real_entry(x)
}

#[unsafe(export_name = "my_sym")]
pub fn rust2024_export(x: u64) -> u64 {
    real_entry(x)
}

#[unsafe(no_mangle)]
pub fn rust2024_nomangle(x: u64) -> u64 {
    real_entry(x)
}

#[test]
fn test_helper(x: u64) -> u64 {
    real_helper(x)
}

fn real_forward(x: u64) -> u64 {
    real_target(x)
}
"""
        sources = [("src/lib.rs", rs_source, _mask_rs_noncode(rs_source))]
        records = {r["name"]: r for r in _rs_function_records(sources=sources)}
        self.assertTrue(records["from"]["is_trait_impl"])
        self.assertFalse(records["from"]["private"])
        self.assertTrue(records["wake"]["is_trait_impl"])
        self.assertFalse(records["wake"]["private"])
        # HRTB `for<'a>` and `->` arrow inside generic bounds must NOT misclassify inherent impl as trait impl.
        self.assertFalse(records["delegate_hrtb"]["is_trait_impl"])
        self.assertTrue(records["trait_with_arrow"]["is_trait_impl"])
        self.assertFalse(records["trait_with_arrow"]["private"])
        self.assertTrue(records["Pin_LocalHash"]["is_ffi_export"])
        self.assertTrue(records["c_entry"]["is_ffi_export"])
        self.assertTrue(records["rust2024_export"]["is_ffi_export"])
        self.assertTrue(records["rust2024_nomangle"]["is_ffi_export"])
        self.assertTrue(records["test_helper"]["is_test_fn"])

        cands = _rs_direct_forwarding_wrapper_candidates(sources=sources)
        names = {c["names"][0] for c in cands}
        self.assertEqual(names, {"iter", "delegate_hrtb", "real_forward"})

    def test_kotlin_sdk_generated_and_java_interop_classification(self) -> None:
        """Kotlin imports classify SDK, generated Android classes, and .java interop cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Lint test stubs (.kt and .java) under src/test/resources must not create
            # false edges, poison kotlin_packages, or trigger false kotlin_java_interop.
            _write(
                root,
                "lint/src/test/resources/ActivityStub.kt",
                "package android.app\nopen class Activity\n",
            )
            _write(
                root,
                "lint/src/test/resources/android/app/Service.java",
                "package android.app;\npublic class Service {}\n",
            )
            # Real compat shim in androidx.* package.
            _write(
                root,
                "app/src/main/java/androidx/recyclerview/widget/CompatHelper.kt",
                "package androidx.recyclerview.widget\nclass CompatHelper\n",
            )
            # Same-repo Java file (top-level + inner class).
            _write(
                root,
                "app/src/main/java/org/example/legacy/JavaBridge.java",
                "package org.example.legacy;\npublic class JavaBridge { public static class Inner {} }\n",
            )
            # Real Kotlin consumer.
            _write(
                root,
                "app/src/main/java/org/example/app/ui/MainScreen.kt",
                "\n".join([
                    "package org.example.app.ui",
                    "import android.app.Activity",
                    "import android.app.Service",
                    "import android.app.Fragment",
                    "import androidx.recyclerview.widget.CompatHelper",
                    "import androidx.recyclerview.widget.RecyclerView",
                    "import org.example.app.R",
                    "import org.example.app.BuildConfig",
                    "import org.example.app.BR",
                    "import org.example.app.databinding.MainScreenBinding",
                    "import org.example.legacy.JavaBridge",
                    "import org.example.legacy.JavaBridge.Inner",
                    "import org.example.app.ui.TrulyMissingClass",
                    "class MainScreen(val c: CompatHelper)",
                ]) + "\n",
            )

            graph = build_shared_graph(str(root))
            # .java files are not added as graph vertices.
            self.assertFalse(any(v.endswith(".java") for v in graph["vertices"]))
            # Real compat shim import STILL resolves as a real edge!
            self.assertTrue(
                any(
                    src.endswith("MainScreen.kt") and dst.endswith("CompatHelper.kt")
                    for src, dst in graph["edges"]
                )
            )
            unres = {
                (u.get("reason"), u["raw_import"])
                for u in graph["unresolved_imports"]
            }
            ext = {
                (e.get("reason"), e["raw_import"])
                for e in graph["external_imports"]
            }
            # Only the genuinely missing internal Kotlin class is unresolved.
            self.assertEqual(unres, {("kotlin_unresolved", "org.example.app.ui.TrulyMissingClass")})
            # ActivityStub.kt must NEVER be an edge target for android.app.Activity!
            self.assertFalse(
                any(dst.endswith("ActivityStub.kt") for _src, dst in graph["edges"])
            )
            self.assertIn(("kotlin_external", "android.app.Activity"), ext)
            self.assertIn(("kotlin_external", "android.app.Service"), ext)
            self.assertNotIn(("kotlin_java_interop", "android.app.Service"), ext)
            self.assertIn(("kotlin_external", "android.app.Fragment"), ext)
            self.assertIn(("kotlin_external", "androidx.recyclerview.widget.RecyclerView"), ext)
            self.assertIn(("kotlin_generated", "org.example.app.R"), ext)
            self.assertIn(("kotlin_generated", "org.example.app.BuildConfig"), ext)
            self.assertIn(("kotlin_generated", "org.example.app.BR"), ext)
            self.assertIn(("kotlin_generated", "org.example.app.databinding.MainScreenBinding"), ext)
            self.assertIn(("kotlin_java_interop", "org.example.legacy.JavaBridge"), ext)
            self.assertIn(("kotlin_java_interop", "org.example.legacy.JavaBridge.Inner"), ext)

        # Direct helper checks (including frozenset zero-copy acceptance).
        pkgs = frozenset({"org.example.app.ui"})
        self.assertFalse(kotlin_is_internal_import("android.os.Bundle", frozenset({"android.os"})))
        self.assertTrue(kotlin_is_generated_import("org.example.app.BuildConfig", pkgs))
        self.assertTrue(kotlin_is_generated_import("org.example.app.databinding.FooBinding", pkgs))
        # Single-segment root prefixes must not match generated Android classes.
        self.assertFalse(kotlin_is_generated_import("org.R", pkgs))
        self.assertFalse(kotlin_is_generated_import("org.BuildConfig", pkgs))
        self.assertFalse(kotlin_is_generated_import("org.databinding.FooBinding", pkgs))

    def test_rust_workspace_reexport_aliases_macros_inline_mods_and_shadowed_ext(self) -> None:
        """Rust index resolves crate aliases, glob submodules, macro_export, proc_macro_derive, inline mods, and shadowed external deps."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Crate 1: infra crate with errors module + #[macro_export] inside submodule + inline mod.
            _write(root, "infra/Cargo.toml", '[package]\nname = "my-infra"\nversion = "0.1.0"\n')
            _write(
                root,
                "infra/src/lib.rs",
                "pub mod errors;\npub mod support;\npub mod chat;\n",
            )
            _write(root, "infra/src/errors.rs", "pub struct RetryLater;\n")
            _write(
                root,
                "infra/src/support.rs",
                "#[macro_export]\nmacro_rules! bridge_handle { () => {}; }\n",
            )
            _write(
                root,
                "infra/src/chat.rs",
                "pub mod remote_derives {\n    pub struct Entitlement;\n}\n",
            )

            # Crate 2: facade crate re-exporting `my_infra as infra` + glob `pub use api::*;`.
            _write(
                root,
                "facade/Cargo.toml",
                '[package]\nname = "my-facade"\nversion = "0.1.0"\n[dependencies]\nmy-infra = { path = "../infra" }\n',
            )
            _write(
                root,
                "facade/src/lib.rs",
                "pub mod api;\npub use my_infra as infra;\npub use api::*;\n",
            )
            _write(root, "facade/src/api.rs", "pub mod receipts;\n")
            _write(root, "facade/src/api/receipts.rs", "pub struct Receipt;\n")

            # Crate 3: proc-macro crate exporting #[proc_macro_derive(IsCType)].
            _write(root, "macros/Cargo.toml", '[package]\nname = "my-macros"\nversion = "0.1.0"\n')
            _write(
                root,
                "macros/src/lib.rs",
                "#[proc_macro_derive(IsCType, attributes(capi))]\npub fn derive_is_ctype() {}\n",
            )

            # Crate 4: consumer crate with shadowed local `mod jni;` + dotted workspace Cargo dep `jni.workspace = true`.
            _write(
                root,
                "app/Cargo.toml",
                '[package]\nname = "my-app"\nversion = "0.1.0"\n[dependencies]\njni.workspace = true\nserde.version = "1.0"\n',
            )
            _write(root, "app/src/lib.rs", "pub mod jni;\npub mod consumer;\npub mod other;\n")
            _write(
                root,
                "app/src/jni.rs",
                "pub struct SharedSym;\nuse jni::objects::JObject;\nuse crate::jni::TrulyMissing;\n",
            )
            _write(
                root,
                "app/src/other.rs",
                "use jni::*;\nuse jni;\nuse jni::SharedSym;\nuse serde::Serialize;\n",
            )
            _write(
                root,
                "app/src/consumer.rs",
                "\n".join([
                    "use my_facade::infra::errors::RetryLater;",
                    "use my_facade::receipts::Receipt;",
                    "use my_facade::receipts::*;",
                    "use my_infra::*;",
                    "use my_infra::bridge_handle;",
                    "use my_infra::chat::remote_derives::Entitlement;",
                    "use my_macros::IsCType;",
                    "pub fn use_all() {}",
                ]) + "\n",
            )

            graph = build_shared_graph(str(root))
            edges = {
                (Path(s).relative_to(root).as_posix(), Path(d).relative_to(root).as_posix())
                for s, d in graph["edges"]
            }
            self.assertIn(("app/src/consumer.rs", "infra/src/errors.rs"), edges)
            self.assertIn(("app/src/consumer.rs", "facade/src/api/receipts.rs"), edges)
            self.assertIn(("app/src/consumer.rs", "infra/src/lib.rs"), edges)
            self.assertIn(("app/src/consumer.rs", "infra/src/support.rs"), edges)
            self.assertIn(("app/src/consumer.rs", "infra/src/chat.rs"), edges)
            self.assertIn(("app/src/consumer.rs", "macros/src/lib.rs"), edges)

            unres = {
                (u.get("reason"), u["raw_import"])
                for u in graph["unresolved_imports"]
            }
            ext = {
                (e.get("reason"), e["raw_import"])
                for e in graph["external_imports"]
            }
            self.assertEqual(unres, {("rust_unresolved", "crate::jni::TrulyMissing")})
            # Sibling module `other.rs` importing shadowed external crate `jni` must NOT edge to `app/src/jni.rs`.
            self.assertNotIn(("app/src/other.rs", "app/src/jni.rs"), edges)
            self.assertIn(("rust_external", "jni::objects::JObject"), ext)
            self.assertIn(("rust_external", "jni"), ext)
            self.assertIn(("rust_external", "jni::SharedSym"), ext)
            self.assertIn(("rust_external", "serde::Serialize"), ext)
            # Direct helper check for dotted Cargo dependency syntax.
            self.assertEqual(
                rust_cargo_external_deps("[dependencies]\njni.workspace = true\nserde.version = \"1.0\"\n[dependencies.tokio]\nworkspace = true\n"),
                {"jni", "serde", "tokio"},
            )

    def test_is_test_file_recognizes_pascalcase_and_hyphen_ts_js_tests(self) -> None:
        self.assertTrue(_is_test_file("node/ts/test/AccountKeysTest.ts"))
        self.assertTrue(_is_test_file("node/ts/test/ProtocolTests.ts"))
        self.assertTrue(_is_test_file("node/ts/test/ZKGroup-test.ts"))
        self.assertTrue(_is_test_file("web/WidgetSpec.tsx"))
        self.assertTrue(_is_test_file("web/legacy-spec.js"))
        # Production files must not be misclassified as tests.
        self.assertFalse(_is_test_file("src/Contest.ts"))
        self.assertFalse(_is_test_file("src/TestRunner.ts"))
        self.assertFalse(_is_test_file("src/Attestation.js"))


if __name__ == "__main__":
    unittest.main()
