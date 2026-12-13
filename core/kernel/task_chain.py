"""Bounded multi-stage agent task-chain orchestration (kernel_task_chain)."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from core.kernel import runtime as _rt
from core.kernel.runtime import (
    _build_kernel_graph,
    _kernel_error,
    _validate_scan_root,
    graph_content_signature,
)
from core.kernel.receipts import (
    _normalize_receipt_task,
    _attach_task_receipt,
)
from core.kernel.work_policy import (
    kernel_resolve_target,
    kernel_evidence_needs,
    kernel_capability_match,
    kernel_work,
)

def kernel_task_chain(
    scan_root: str,
    task: str,
    *,
    target_files: Optional[List[str]] = None,
    top_n: int = 8,
    neighborhood_limit: int = 8,
    include_candidates: bool = False,
    goal: str = "auto",
    depth: str = "auto",
    ui_selector: Optional[str] = None,
    full_engine: bool = False,
    full_engine_edges: bool = False,
    frame_only: bool = False,
) -> Dict[str, Any]:
    """Execute the full task pipeline in-process with shared graph reuse and HMAC receipt chaining."""
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if not isinstance(task, str) or not task.strip():
        return _kernel_error("empty_chain_task", "Task chain requires a non-empty task.")

    # Warm the SharedGraph once in-process so all stages reuse the same snapshot.
    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    graph_sig = (graph.get("cache") or {}).get("graph_content_signature") or (
        graph_content_signature(graph) if graph_content_signature is not None else None
    )

    orient_raw = _rt._resolve_hook("kernel_work", kernel_work)(
        scan_root=scan_root,
        task=task,
        target_files=target_files or None,
        goal=goal,
        depth=depth,
        ui_selector=ui_selector,
        full_engine=full_engine,
        full_engine_edges=full_engine_edges,
        frame_only=frame_only,
    )
    if orient_raw.get("error"):
        return orient_raw
    try:
        from core.portable_agent import (
            doctor as portable_doctor,
            dynamic_context as portable_dynamic_context,
            orientation_surface as portable_orientation_surface,
        )
        support = (portable_doctor(scan_root).get("target_support", {}) or {})
        orient_raw = dict(orient_raw)
        orient_raw["portable_agent_surface"] = portable_orientation_surface()
        orient_raw["target_support"] = support
        orient_raw["dynamic_context"] = portable_dynamic_context(scan_root)
        reason = str(support.get("reason") or "")
        if support.get("topology_ready"):
            portable_state = "TARGET_TOPOLOGY_READY"
        elif reason == "NO_STABLE_TOPOLOGY_SOURCE_FILES":
            portable_state = "TARGET_TOPOLOGY_LANGUAGE_UNSUPPORTED"
        else:
            portable_state = "TARGET_TOPOLOGY_UNAVAILABLE"
        orient_raw["portable_agent_state"] = portable_state
        orient_raw["portable_agent_reason"] = reason
    except Exception:
        pass
    orient_res = _attach_task_receipt(
        orient_raw, "orient", task, scan_root, inherited_graph_signature=graph_sig
    )

    resolve_raw = _rt._resolve_hook("kernel_resolve_target", kernel_resolve_target)(
        scan_root,
        task,
        target_files=target_files or None,
        top_n=top_n,
        neighborhood_limit=neighborhood_limit,
    )
    if resolve_raw.get("error"):
        return resolve_raw
    resolve_res = _attach_task_receipt(
        resolve_raw, "resolve-target", task, scan_root, inherited_graph_signature=graph_sig
    )

    evidence_raw = _rt._resolve_hook("kernel_evidence_needs", kernel_evidence_needs)(
        scan_root,
        task,
        target_files=target_files or None,
        top_n=top_n,
        neighborhood_limit=neighborhood_limit,
    )
    if evidence_raw.get("error"):
        return evidence_raw
    evidence_res = _attach_task_receipt(
        evidence_raw, "evidence-needs", task, scan_root, inherited_graph_signature=graph_sig
    )

    cap_raw = _rt._resolve_hook("kernel_capability_match", kernel_capability_match)(
        scan_root,
        task,
        target_files=target_files or None,
        top_n=top_n,
        neighborhood_limit=neighborhood_limit,
    )
    if cap_raw.get("error"):
        return cap_raw
    cap_res = _attach_task_receipt(
        cap_raw, "capability-match", task, scan_root, inherited_graph_signature=graph_sig
    )

    stages_executed = ["orient", "resolve-target", "evidence-needs", "capability-match"]
    receipt_chain = [
        orient_res.get("receipt"),
        resolve_res.get("receipt"),
        evidence_res.get("receipt"),
        cap_res.get("receipt"),
    ]
    final_receipt = cap_res.get("receipt")
    final_next = cap_res.get("next")
    cand_summary = None

    if include_candidates:
        try:
            from core.candidate_provenance import run_candidate_provenance
            cand_raw = run_candidate_provenance(
                scan_root,
                task,
                include_capability_match=True,
            )
            cand_res = _attach_task_receipt(
                cand_raw,
                "candidate-capability-match",
                task,
                scan_root,
                inherited_graph_signature=graph_sig,
            )
            stages_executed.append("candidate-capability-match")
            receipt_chain.append(cand_res.get("receipt"))
            final_receipt = cand_res.get("receipt")
            final_next = cand_res.get("next")
            cand_summary = {
                "candidate_selection": cand_res.get("candidate_selection"),
                "candidate_capability_match": cand_res.get("candidate_capability_match"),
                "discovery_binding": cand_res.get("discovery_binding"),
            }
        except Exception as exc:
            cand_summary = {"error": f"candidate_provenance_failed:{type(exc).__name__}:{exc}"}

    if frame_only:
        tr = resolve_res.get("target_resolution") or {}
        tr_res = tr.get("resolution") if isinstance(tr.get("resolution"), dict) else {}
        compact_tr = {
            "stage": tr.get("stage"),
            "status": tr_res.get("state") or tr.get("status") or tr.get("stage"),
            "reason": tr_res.get("reason") or tr.get("reason"),
            "targets": list(tr_res.get("selected_targets") or tr.get("targets") or []),
            "explicit_targets": list(tr_res.get("explicit_targets") or tr.get("explicit_targets") or []),
            "resolution": {
                "state": tr_res.get("state") or tr.get("status"),
                "reason": tr_res.get("reason") or tr.get("reason"),
                "selected_targets": list(tr_res.get("selected_targets") or tr.get("targets") or []),
                "explicit_targets": list(tr_res.get("explicit_targets") or tr.get("explicit_targets") or []),
            },
        }
        ev = evidence_res.get("evidence_need_derivation") or {}
        ev_needed = [row for row in (ev.get("evidence_needed") or []) if isinstance(row, dict)]
        compact_ev = {
            "stage": ev.get("stage"),
            "target_resolution_state": ev.get("target_resolution_state"),
            "task_intent": ev.get("task_intent") or ev.get("stage"),
            "required_evidence": ev.get("required_evidence") or [
                row.get("evidence_class") or row.get("need")
                for row in ev_needed
                if row.get("evidence_class") or row.get("need")
            ],
            "missing_evidence": ev.get("missing_evidence") or [
                row.get("need")
                for row in ev_needed
                if row.get("need")
            ],
            "evidence_needed": [
                {
                    "need": row.get("need"),
                    "evidence_class": row.get("evidence_class"),
                    "priority": row.get("priority"),
                }
                for row in ev_needed[:6]
            ],
        }
        cs = cap_res.get("capability_selection") or {}
        cand_caps = [row for row in (cs.get("candidate_capabilities") or []) if isinstance(row, dict)]
        rec_caps = [
            row.get("capability")
            for row in cand_caps
            if row.get("capability")
        ]
        cs_summary = cs.get("summary") if isinstance(cs.get("summary"), dict) else {}
        compact_cs = {
            "stage": cs.get("stage"),
            "status": cs.get("status") or cs_summary.get("status") or cs.get("stage"),
            "selected": cs.get("selected") if cs.get("selected") is not None else (rec_caps[0] if rec_caps else None),
            "recommended_capabilities": cs.get("recommended_capabilities") or rec_caps,
            "candidate_capabilities": [
                {
                    "capability": row.get("capability"),
                    "covers_evidence_classes": row.get("covers_evidence_classes"),
                    "aggregate_score": row.get("aggregate_score"),
                }
                for row in cand_caps[:6]
            ],
            "uncovered_needs": list(cs.get("uncovered_needs") or []),
        }
        return {
            "schema_version": "plw-task-chain-v1",
            "mode": "chain",
            "frame_only": True,
            "task": task,
            "normalized_task": _normalize_receipt_task(task),
            "scan_root": os.path.abspath(scan_root),
            "graph_signature": graph_sig,
            "stages_executed": stages_executed,
            "orient": {
                "portable_agent_state": orient_res.get("portable_agent_state"),
                "portable_agent_reason": orient_res.get("portable_agent_reason"),
                "agent_decision_frame": orient_res.get("agent_decision_frame"),
                "readiness": orient_res.get("readiness"),
            },
            "target_resolution": compact_tr,
            "evidence_need_derivation": compact_ev,
            "capability_selection": compact_cs,
            "receipt": final_receipt,
            "next": final_next,
            "detail_contract": {
                "frame_only": True,
                "omitted": ["receipt_chain", "orient.dynamic_context", "orient.skill_handoff", "orient.ui_source_handoff", "candidate_provenance"],
                "full_output_hint": "omit --frame-only to retrieve full chain payload",
            },
            "authority": {
                "read_only": True,
                "single_process_receipt_chained": True,
                "hmac_provenance_sealed": True,
                "execute_runtime": False,
                "mutate_source": False,
                "commit_truth": False,
            },
        }

    return {
        "schema_version": "plw-task-chain-v1",
        "mode": "chain",
        "task": task,
        "normalized_task": _normalize_receipt_task(task),
        "scan_root": os.path.abspath(scan_root),
        "graph_signature": graph_sig,
        "stages_executed": stages_executed,
        "receipt_chain": receipt_chain,
        "orient": {
            "portable_agent_state": orient_res.get("portable_agent_state"),
            "portable_agent_reason": orient_res.get("portable_agent_reason"),
            "dynamic_context": orient_res.get("dynamic_context"),
            "agent_decision_frame": orient_res.get("agent_decision_frame"),
            "skill_handoff": orient_res.get("skill_handoff"),
            "ui_source_handoff": orient_res.get("ui_source_handoff"),
            "readiness": orient_res.get("readiness"),
        },
        "target_resolution": resolve_res.get("target_resolution"),
        "evidence_need_derivation": evidence_res.get("evidence_need_derivation"),
        "capability_selection": cap_res.get("capability_selection"),
        "candidate_provenance": cand_summary,
        "receipt": final_receipt,
        "next": final_next,
        "authority": {
            "read_only": True,
            "single_process_receipt_chained": True,
            "hmac_provenance_sealed": True,
            "execute_runtime": False,
            "mutate_source": False,
            "commit_truth": False,
        },
    }
