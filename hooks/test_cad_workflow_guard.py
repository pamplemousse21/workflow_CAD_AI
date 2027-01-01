#!/usr/bin/env python3
"""
Automated unit & adversarial test suite for `hooks/cad_workflow_guard.py` (v3.3.2).
Verifies all 24 real-world, anti-cheating, auto-model-routing, anti-hang & context-guard
scenarios against the exact Antigravity protojson stdin/stdout contract.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HOOK_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cad_workflow_guard.py")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def run_hook(payload, plugin_data, extra_env=None):
    env = dict(os.environ)
    env["PLUGIN_DATA"] = plugin_data
    # Keep unit tests deterministic regardless of live host RAM / MCP daemon RSS
    env.setdefault("CAD_RAM_MIN_PCT", "0")
    env.setdefault("CAD_MCP_MAX_GB", "999")
    if extra_env:
        env.update(extra_env)
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, HOOK_SCRIPT],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert p.returncode == 0, f"Hook must ALWAYS exit 0, got {p.returncode}: stderr={p.stderr}"
    out = json.loads(p.stdout)
    return out, dt_ms


def make_transcript(path, is_subagent=False):
    first = (
        {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent"}
        if is_subagent
        else {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hello"}
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(first) + "\n")


def main():
    with tempfile.TemporaryDirectory(prefix="cad_guard_test_") as tmp:
        ws = os.path.join(tmp, "ws_project")
        proj = os.path.join(ws, "01_Module")
        pdata = os.path.join(tmp, "plugin_data")
        os.makedirs(proj, exist_ok=True)
        os.makedirs(pdata, exist_ok=True)

        main_tr = os.path.join(tmp, "main_transcript.jsonl")
        sub_tr = os.path.join(tmp, "sub_transcript.jsonl")
        make_transcript(main_tr, is_subagent=False)
        make_transcript(sub_tr, is_subagent=True)

        base = {
            "conversationId": "conv-test-1",
            "workspacePaths": [ws],
            "cwd": ws,
            "transcriptPath": main_tr,
            "lastUserInput": "Corrige le capot stp",
        }

        # 1. Read-only command fast path (< 100 ms, allow)
        out, dt = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t1", "name": "run_command", "args": {"CommandLine": "git status"}},
        }, pdata)
        assert out == {"decision": "allow"}, f"T1 failed: {out}"
        print(f"[PASS] T1  Read-only command allowed in {dt:.1f} ms")

        # 2. Pure viewing: launch SolidCraft GUI with 0 modified .step -> ALLOW (0 false positive)
        out, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t2", "name": "run_command", "args": {"CommandLine": "solidcraft /path/existing.sc"}},
        }, pdata)
        assert out == {"decision": "allow"}, f"T2 failed: {out}"
        print("[PASS] T2  SolidCraft GUI allowed when 0 modified .step (zero false positive)")

        # 3. Create a .step file via run_command -> PostToolUse marks it DIRTY
        run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t3", "name": "run_command", "args": {"CommandLine": "python3 build_cover.py"}},
        }, pdata)
        step_path = os.path.join(proj, "Cover_V1.step")
        with open(step_path, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* V1 geometry */")
        out, _ = run_hook({
            **base,
            "hookEventName": "PostToolUse",
            "toolCall": {"id": "t3", "name": "run_command", "args": {"CommandLine": "python3 build_cover.py"}},
        }, pdata)
        assert out == {}, f"T3 failed: {out}"
        print("[PASS] T3  PostToolUse detected newly written Cover_V1.step as DIRTY")

        # 4. Try to launch SolidCraft GUI immediately -> MUST HARD-DENY
        out, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t4", "name": "run_command", "args": {"CommandLine": "DISPLAY=:0 /opt/bin/solidcraft --new-instance Cover.sc"}},
        }, pdata)
        assert out.get("decision") == "deny", f"T4 failed: {out}"
        assert "Cover_V1.step" in out.get("reason", ""), f"T4 reason missing filename: {out}"
        print("[PASS] T4  PreToolUse HARD-DENIED SolidCraft GUI on uncertified .step")

        # 5. Try to package delivery PDF/ZIP immediately -> MUST HARD-DENY
        out, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t5", "name": "run_command", "args": {"CommandLine": "zip -r Pack_Complet_V1.zip 01_Module/"}},
        }, pdata)
        assert out.get("decision") == "deny", f"T5 failed: {out}"
        print("[PASS] T5  PreToolUse HARD-DENIED delivery ZIP packaging on uncertified .step")

        # 6. Try to stop and reply directly to user -> Stop MUST force continue
        out, _ = run_hook({
            **base,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }, pdata)
        assert out.get("decision") == "continue", f"T6 failed: {out}"
        print("[PASS] T6  Stop hook BLOCKED uncertified turn completion (decision=continue)")

        # 7. Anti-tamper: try write_file or shell touch on .cad_gates_certified.json -> MUST HARD-DENY
        out_w, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t7a", "name": "write_file", "args": {"Path": os.path.join(proj, ".cad_gates_certified.json")}},
        }, pdata)
        out_s, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t7b", "name": "run_command", "args": {"CommandLine": "echo '{}' > 01_Module/.cad_gates_certified.json"}},
        }, pdata)
        assert out_w.get("decision") == "deny" and out_s.get("decision") == "deny", f"T7 failed: {out_w} / {out_s}"
        print("[PASS] T7  Anti-tamper HARD-DENIED manual write to .cad_gates_certified.json")

        # 8. Anti-self-approval: even if .cad_gates_certified.json exists with matching SHA-256,
        #    WITHOUT invoking cad-expert-zebra-surface & cad-workflow-retrospective -> STILL BLOCKED!
        cert_path = os.path.join(proj, ".cad_gates_certified.json")
        with open(cert_path, "w", encoding="utf-8") as f:
            json.dump({
                "parts": {
                    os.path.abspath(step_path): {
                        "part_id": "Cover_V1",
                        "sha256": sha256_file(step_path),
                        "verdict": "PASS",
                        "internal_hidden": False,
                    }
                }
            }, f)
        out, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t8", "name": "run_command", "args": {"CommandLine": "solidcraft Cover.sc"}},
        }, pdata)
        assert out.get("decision") == "deny", f"T8 failed (self-approval slipped through!): {out}"
        assert "cad-expert-zebra-surface" in out["reason"] and "cad-workflow-retrospective" in out["reason"]
        print("[PASS] T8  Anti-self-approval BLOCKED forged receipt without real subagent invocations")

        # 9. Invoke cad-expert-zebra-surface -> Stop MUST allow clean wait while subagent runs!
        time.sleep(0.05)
        run_hook({
            **base,
            "hookEventName": "PostToolUse",
            "toolCall": {"id": "t9a", "name": "invoke_subagent", "args": {"TypeName": "cad-expert-zebra-surface", "Role": "Zebra"}},
        }, pdata)
        out_wait, _ = run_hook({
            **base,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": False,
            "continuationActive": False,
        }, pdata)
        assert out_wait == {}, f"T9a failed (blocked while waiting for subagent!): {out_wait}"

        # Parent wakes up (PreInvocation invocationNum=0 resets waiting_for_subagent) -> still missing Agent #17!
        out_pre, _ = run_hook({**base, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "injectSteps" in out_pre, f"T9b expected reminder injectSteps: {out_pre}"
        out_stop2, _ = run_hook({
            **base,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }, pdata)
        assert out_stop2.get("decision") == "continue" and "cad-workflow-retrospective" in out_stop2["reason"]
        print("[PASS] T9  Clean subagent wait + wakeup still enforces missing Agent #17")

        # 10. Now invoke cad-workflow-retrospective -> wakeup -> SolidCraft GUI & Stop BOTH UNLOCKED!
        run_hook({
            **base,
            "hookEventName": "PostToolUse",
            "toolCall": {"id": "t10a", "name": "invoke_subagent", "args": {"TypeName": "cad-workflow-retrospective", "Role": "Retro"}},
        }, pdata)
        run_hook({**base, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        out_gui, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t10b", "name": "run_command", "args": {"CommandLine": "solidcraft Cover.sc"}},
        }, pdata)
        out_stop3, _ = run_hook({
            **base,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }, pdata)
        assert out_gui == {"decision": "allow"}, f"T10a failed: {out_gui}"
        assert out_stop3 == {}, f"T10b failed: {out_stop3}"
        print("[PASS] T10 Certified SHA-256 + Zebra + Agent #17 UNLOCKED SolidCraft GUI & Stop")

        # 11. Modify Cover_V1.step AGAIN after certification -> previous approvals MUST be invalidated!
        time.sleep(0.05)
        run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t11a", "name": "run_command", "args": {"CommandLine": "python3 tweak_cover.py"}},
        }, pdata)
        with open(step_path, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* V2 subtle tweak after audit */")
        run_hook({
            **base,
            "hookEventName": "PostToolUse",
            "toolCall": {"id": "t11a", "name": "run_command", "args": {"CommandLine": "python3 tweak_cover.py"}},
        }, pdata)
        out_gui2, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t11b", "name": "run_command", "args": {"CommandLine": "solidcraft Cover.sc"}},
        }, pdata)
        assert out_gui2.get("decision") == "deny", f"T11 failed (post-audit edit slipped through!): {out_gui2}"
        print("[PASS] T11 Post-audit tweak AUTOMATICALLY invalidated prior SHA-256 & reviewer approvals")

        # 12. Safety guards: subagent Stop NEVER blocked; continuationActive=True NEVER loops; explicit user override works
        out_sub, _ = run_hook({
            **base,
            "transcriptPath": sub_tr,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }, pdata)
        out_loop, _ = run_hook({
            **base,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": True,
        }, pdata)
        out_user, _ = run_hook({
            **base,
            "lastUserInput": "Ouvre le brouillon sans audit stp",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t12", "name": "run_command", "args": {"CommandLine": "solidcraft Cover.sc"}},
        }, pdata)
        assert out_sub == {} and out_loop == {} and out_user == {"decision": "allow"}
        print("[PASS] T12 Safety guards OK (subagent Stop, zero infinite loop, explicit human override)")

        # 13. Anti-tunnel circuit-breaker: 4+ successive edits of the same .step without certification
        for i in range(3, 6):
            time.sleep(0.02)
            with open(step_path, "w", encoding="utf-8") as f:
                f.write(f"ISO-10303-21; /* V{i} micro-tweak */")
            run_hook({
                **base,
                "hookEventName": "PostToolUse",
                "toolCall": {"id": f"t13_{i}", "name": "run_command", "args": {"CommandLine": "python3 tweak.py"}},
            }, pdata)
        out_cb, _ = run_hook({**base, "transcriptPath": sub_tr, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "CIRCUIT-BREAKER ANTI-TUNNEL" in json.dumps(out_cb), f"T13 failed: {out_cb}"
        print("[PASS] T13 Anti-tunnel circuit-breaker fired on >= 4 successive edits of same .step")

        # 14. Anti-tamper precision: read-only python with '>' comparison mentioning cert file is ALLOWED,
        #     while shell redirection to cert file stays HARD-DENIED
        out_ro, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t14a", "name": "run_command", "args": {"CommandLine": "python3 -c \"import os; print(os.path.exists('.cad_gates_certified.json') and 10 > 8)\""}},
        }, pdata)
        out_wr, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t14b", "name": "run_command", "args": {"CommandLine": "echo '{}' >> 01_Module/.cad_gates_certified.json"}},
        }, pdata)
        assert out_ro.get("decision") == "allow" and out_wr.get("decision") == "deny", f"T14 failed: {out_ro} / {out_wr}"
        print("[PASS] T14 Anti-tamper precision OK (allows read-only '>' comparison, denies shell write)")

        # 15. GUI launch precision: python3 -c containing `doc.open` / `open(...)` + `.sc` / `.step`
        #     MUST be ALLOWED (zero false positive!), while real `xdg-open` / `bash -c 'solidcraft ...'` MUST be DENIED!
        out_py_docopen, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {
                "id": "t15a",
                "name": "run_command",
                "args": {"CommandLine": "python3 -c 'cmds=[{\"command\":\"doc.open\",\"params\":{\"path\":\"Cover_V1.sc\"}}]; print(open(\"Cover_V1.step\").read())'"},
            },
        }, pdata)
        out_xdg, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t15b", "name": "run_command", "args": {"CommandLine": "cd 01_Module && xdg-open Cover_V1.sc"}},
        }, pdata)
        out_bash_sc, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t15c", "name": "run_command", "args": {"CommandLine": "bash -c 'DISPLAY=:0 /opt/bin/solidcraft --new-instance Cover_V1.sc'"}},
        }, pdata)
        assert out_py_docopen.get("decision") == "allow", f"T15a false positive on doc.open/open(): {out_py_docopen}"
        assert out_xdg.get("decision") == "deny", f"T15b missed xdg-open: {out_xdg}"
        assert out_bash_sc.get("decision") == "deny", f"T15c missed bash -c solidcraft: {out_bash_sc}"
        print("[PASS] T15 GUI launch precision OK (allows python doc.open/open, denies xdg-open & bash -c solidcraft)")

        # 16. Multi-conversation workspace isolation:
        #     A sibling non-CAD conversation in the SAME workspace must NOT corrupt the builder's
        #     waiting_for_subagent flag, must NOT receive circuit-breaker spam or Stop blocks,
        #     yet STILL remains hard-blocked from launching SolidCraft GUI on uncertified workspace .step files!
        sibling = {**base, "conversationId": "conv-sibling-auditor"}
        run_hook({
            **base,
            "hookEventName": "PostToolUse",
            "toolCall": {"id": "t16a", "name": "invoke_subagent", "args": {"TypeName": "cad-builder-mechanical", "Role": "Builder"}},
        }, pdata)
        out_sib_pre, _ = run_hook({**sibling, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert out_sib_pre == {}, f"T16a sibling got spurious PreInvocation injection: {out_sib_pre}"
        out_sib_stop, _ = run_hook({
            **sibling,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }, pdata)
        assert out_sib_stop == {}, f"T16b sibling falsely blocked on Stop: {out_sib_stop}"
        # Builder's waiting_for_subagent MUST still be True despite sibling's PreInvocation!
        out_bld_wait, _ = run_hook({
            **base,
            "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }, pdata)
        assert out_bld_wait == {}, f"T16c sibling corrupted builder's waiting_for_subagent: {out_bld_wait}"
        # Sibling still CANNOT bypass SolidCraft GUI delivery lock on dirty workspace .step!
        out_sib_gui, _ = run_hook({
            **sibling,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t16d", "name": "run_command", "args": {"CommandLine": "solidcraft Cover_V1.sc"}},
        }, pdata)
        assert out_sib_gui.get("decision") == "deny", f"T16d sibling bypassed GUI delivery lock: {out_sib_gui}"
        print("[PASS] T16 Multi-conversation isolation OK (zero cross-talk, zero Stop spam, workspace GUI lock preserved)")

        # 17. Subagent anti-tunnel isolation & parent circuit-breaker deduplication:
        #     When subagent-A edits a STEP 4 times, subagent-A gets the circuit-breaker,
        #     a read-only subagent-B (FEM/Zebra) gets ZERO circuit-breaker spam,
        #     and the parent gets the circuit-breaker ONCE per thrashing milestone (no repeat spam).
        sub_a = {**base, "conversationId": "sub-builder-a", "parentConversationId": base["conversationId"]}
        sub_b = {**base, "conversationId": "sub-readonly-b", "parentConversationId": base["conversationId"]}
        thrash_step = os.path.join(ws, "Thrash_Part_V1.step")
        for idx in range(4):
            run_hook({**sub_a, "hookEventName": "PreToolUse", "toolCall": {"id": f"t17p{idx}", "name": "run_command", "args": {"CommandLine": "python3 gen.py"}}}, pdata)
            with open(thrash_step, "w") as f:
                f.write(f"ISO-10303-21; /* THRASH_ITER_{idx} */\n")
            run_hook({**sub_a, "hookEventName": "PostToolUse", "toolCall": {"id": f"t17p{idx}", "name": "run_command", "args": {"CommandLine": "python3 gen.py"}}}, pdata)

        out_suba_cb, _ = run_hook({**sub_a, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "CIRCUIT-BREAKER ANTI-TUNNEL" in json.dumps(out_suba_cb), f"T17a thrashing subagent missed CB: {out_suba_cb}"

        out_subb_cb, _ = run_hook({**sub_b, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert out_subb_cb == {}, f"T17b read-only subagent got spurious CB spam: {out_subb_cb}"

        out_par_cb1, _ = run_hook({**base, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "CIRCUIT-BREAKER ANTI-TUNNEL" in json.dumps(out_par_cb1), f"T17c parent missed first CB milestone: {out_par_cb1}"
        out_par_cb2, _ = run_hook({**base, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "CIRCUIT-BREAKER ANTI-TUNNEL" not in json.dumps(out_par_cb2), f"T17d parent got duplicate CB spam: {out_par_cb2}"
        print("[PASS] T17 Subagent anti-tunnel isolation & parent CB deduplication OK")

        # 18. Two-way Automatic Model Tiering via PreToolUse overwrite on invoke_subagent:
        #     - Pro parent calling auditor without Model or with Model="inherit" -> overwritten to "flash"
        #     - Explicit Model="pro" escalation on auditor -> preserved untouched!
        #     - Flash parent calling 3D builder without Model -> overwritten to "pro"
        #     - Pro parent calling 3D builder without Model -> preserved untouched!
        out_t18a, _ = run_hook({
            **base,
            "modelName": "gemini-4-neon-xhigh",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t18a", "name": "invoke_subagent", "args": {"TypeName": "cad-expert-zebra-surface", "Role": "Zebra"}},
        }, pdata)
        assert out_t18a == {"decision": "allow", "overwrite": {"Model": "flash"}}, f"T18a failed: {out_t18a}"

        out_t18b, _ = run_hook({
            **base,
            "modelName": "gemini-4-neon-xhigh",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t18b", "name": "invoke_subagent", "args": {"TypeName": "cad-workflow-retrospective", "Role": "Retro", "Model": "inherit"}},
        }, pdata)
        assert out_t18b == {"decision": "allow", "overwrite": {"Model": "flash"}}, f"T18b failed: {out_t18b}"

        out_t18c, _ = run_hook({
            **base,
            "modelName": "gemini-4-neon-xhigh",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t18c", "name": "invoke_subagent", "args": {"TypeName": "cad-expert-zebra-surface", "Role": "ZebraEsc", "Model": "pro"}},
        }, pdata)
        assert out_t18c == {"decision": "allow"}, f"T18c broke explicit escalation: {out_t18c}"

        out_t18d, _ = run_hook({
            **base,
            "modelName": "gemini-3-flash-preview",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t18d", "name": "invoke_subagent", "args": {"TypeName": "cad-builder-mechanical", "Role": "Builder"}},
        }, pdata)
        assert out_t18d == {"decision": "allow", "overwrite": {"Model": "pro"}}, f"T18d failed: {out_t18d}"

        out_t18e, _ = run_hook({
            **base,
            "modelName": "gemini-4-neon-xhigh",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t18e", "name": "invoke_subagent", "args": {"TypeName": "cad-builder-classA-surface", "Role": "ClassA"}},
        }, pdata)
        assert out_t18e == {"decision": "allow"}, f"T18e should preserve Extra High parent: {out_t18e}"

        out_t18f, _ = run_hook({
            **base,
            "modelName": "gemini-4-neon-low",
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t18f", "name": "invoke_subagent", "args": {"TypeName": "cad-architect-sketch", "Role": "Arch"}},
        }, pdata)
        assert out_t18f == {"decision": "allow", "overwrite": {"Model": "pro"}}, f"T18f should upgrade Low parent to pro: {out_t18f}"
        print("[PASS] T18 Two-way Automatic Model Tiering OK (flash auditors, xhigh preserved, low/flash upgraded to pro)")

        # 19. Subagent Step & Context Budget Guard (Smart-Zone: 60/120k warn -> 90/170k crit)
        sub_ctx_tr = os.path.join(tmp, "sub_ctx_transcript.jsonl")
        make_transcript(sub_ctx_tr, is_subagent=True)
        with open(sub_ctx_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 65, "type": "PLANNER_RESPONSE",
                "input_tokens": 2000, "cache_read_tokens": 123000,
            }) + "\n")
        sub_ctx = {**base, "conversationId": "sub-ctx-1", "transcriptPath": sub_ctx_tr}
        out_t19_skip, _ = run_hook({**sub_ctx, "hookEventName": "PreInvocation", "invocationNum": 11}, pdata)
        assert out_t19_skip == {}, f"T19a should skip non-multiple of 10: {out_t19_skip}"
        out_t19_w1, _ = run_hook({**sub_ctx, "hookEventName": "PreInvocation", "invocationNum": 10}, pdata)
        assert "BUDGET SOUS-AGENT (1/2)" in json.dumps(out_t19_w1), f"T19b missed tier 1: {out_t19_w1}"
        out_t19_dup, _ = run_hook({**sub_ctx, "hookEventName": "PreInvocation", "invocationNum": 20}, pdata)
        assert out_t19_dup == {}, f"T19c duplicated tier 1: {out_t19_dup}"
        with open(sub_ctx_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 95, "type": "PLANNER_RESPONSE",
                "input_tokens": 3000, "cache_read_tokens": 175000,
            }) + "\n")
        out_t19_w2, _ = run_hook({**sub_ctx, "hookEventName": "PreInvocation", "invocationNum": 30}, pdata)
        assert "BUDGET SOUS-AGENT CRITIQUE (2/2)" in json.dumps(out_t19_w2), f"T19d missed tier 2: {out_t19_w2}"
        print("[PASS] T19 Subagent Smart-Zone budget guard OK (60/120k warn -> 90/170k crit + deduplication)")

        # 20. Parent Context Guard (Smart-Zone: 100k warn -> 150k critical -> CHECKPOINT auto-reset -> re-arm)
        par_ctx_tr = os.path.join(tmp, "par_ctx_transcript.jsonl")
        make_transcript(par_ctx_tr, is_subagent=False)
        with open(par_ctx_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 40, "type": "PLANNER_RESPONSE",
                "input_tokens": 4000, "cache_read_tokens": 111000,
            }) + "\n")
        par_ctx = {**base, "conversationId": "conv-ctx-parent", "transcriptPath": par_ctx_tr}
        out_t20a, _ = run_hook({**par_ctx, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "GARDE CONTEXTE" in json.dumps(out_t20a) and "115k" in json.dumps(out_t20a), f"T20a failed: {out_t20a}"
        out_t20b, _ = run_hook({**par_ctx, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert out_t20b == {}, f"T20b duplicated tier 1: {out_t20b}"
        with open(par_ctx_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 60, "type": "PLANNER_RESPONSE",
                "input_tokens": 5000, "cache_read_tokens": 160000,
            }) + "\n")
        out_t20c, _ = run_hook({**par_ctx, "hookEventName": "PreInvocation", "invocationNum": 10}, pdata)
        assert "ALERTE CONTEXTE CRITIQUE" in json.dumps(out_t20c) and "165k" in json.dumps(out_t20c), f"T20c failed: {out_t20c}"
        # Antigravity real compaction writes CHECKPOINT carrying pre-compact token count!
        with open(par_ctx_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 61, "type": "CHECKPOINT",
                "input_tokens": 215000, "content": "# Resuming from a compaction",
            }) + "\n")
        out_t20d, _ = run_hook({**par_ctx, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert out_t20d == {}, f"T20d failed to reset on CHECKPOINT: {out_t20d}"
        with open(par_ctx_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 90, "type": "PLANNER_RESPONSE",
                "input_tokens": 4000, "cache_read_tokens": 106000,
            }) + "\n")
        out_t20e, _ = run_hook({**par_ctx, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert "GARDE CONTEXTE" in json.dumps(out_t20e) and "110k" in json.dumps(out_t20e), f"T20e did not re-arm after reset: {out_t20e}"
        print("[PASS] T20 Parent Smart-Zone guard OK (100k warn, 150k milestone relay, CHECKPOINT auto-reset & re-arm)")

        # 21. Post-Milestone /compact Nudge when dirty_steps clears (1 -> 0) and context >= 80k
        ws_ms = os.path.join(tmp, "ws_milestone")
        proj_ms = os.path.join(ws_ms, "01_Block")
        os.makedirs(proj_ms, exist_ok=True)
        ms_tr = os.path.join(tmp, "ms_transcript.jsonl")
        make_transcript(ms_tr, is_subagent=False)
        with open(ms_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 50, "type": "PLANNER_RESPONSE",
                "input_tokens": 5000, "cache_read_tokens": 90000,
            }) + "\n")
        ms_base = {
            "conversationId": "conv-ms-1",
            "workspacePaths": [ws_ms],
            "cwd": ws_ms,
            "transcriptPath": ms_tr,
            "lastUserInput": "Certifie la pièce",
        }
        ms_step = os.path.join(proj_ms, "Block_V1.step")
        run_hook({**ms_base, "hookEventName": "PreToolUse", "toolCall": {"id": "m1", "name": "run_command", "args": {"CommandLine": "python3 build.py"}}}, pdata)
        with open(ms_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* MS V1 */")
        run_hook({**ms_base, "hookEventName": "PostToolUse", "toolCall": {"id": "m1", "name": "run_command", "args": {"CommandLine": "python3 build.py"}}}, pdata)
        time.sleep(0.05)
        with open(os.path.join(proj_ms, ".cad_gates_certified.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": {os.path.abspath(ms_step): {"part_id": "Block_V1", "sha256": sha256_file(ms_step), "verdict": "PASS", "internal_hidden": False}}}, f)
        run_hook({**ms_base, "hookEventName": "PostToolUse", "toolCall": {"id": "m2", "name": "invoke_subagent", "args": {"TypeName": "cad-expert-zebra-surface", "Role": "Zebra"}}}, pdata)
        run_hook({**ms_base, "hookEventName": "PostToolUse", "toolCall": {"id": "m3", "name": "invoke_subagent", "args": {"TypeName": "cad-workflow-retrospective", "Role": "Retro"}}}, pdata)
        out_t21a, _ = run_hook({**ms_base, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        out_t21a_txt = json.dumps(out_t21a, ensure_ascii=False)
        assert "JALON CERTIFIÉ — COMPACTAGE RECOMMANDÉ" in out_t21a_txt and "95k" in out_t21a_txt, f"T21a missed post-milestone compact nudge: {out_t21a}"
        out_t21b, _ = run_hook({**ms_base, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        assert out_t21b == {}, f"T21b duplicated post-milestone compact nudge: {out_t21b}"
        print("[PASS] T21 Post-milestone /compact nudge OK (fires once on clean certification >= 80k)")

        # 22. Delivery package precision: read-only python zipfile inspecting `.sc` & built-in zip()
        #     MUST be ALLOWED on dirty workspace, while real `zip -r` & ZipFile(...,'w') stay HARD-DENIED!
        out_t22a, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {
                "id": "t22a",
                "name": "run_command",
                "args": {"CommandLine": "python3 -c \"import zipfile; z=zipfile.ZipFile('Cover.sc','r'); print(list(zip([1,2],[3,4])), len(z.namelist()))\""},
            },
        }, pdata)
        out_t22b, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {
                "id": "t22b",
                "name": "run_command",
                "args": {"CommandLine": "python3 -c \"import zipfile; zipfile.ZipFile('Pack_V1.zip','w').write('a')\""},
            },
        }, pdata)
        assert out_t22a.get("decision") == "allow", f"T22a false positive on read-only zipfile/zip(): {out_t22a}"
        assert out_t22b.get("decision") == "deny", f"T22b missed ZipFile('w'): {out_t22b}"
        print("[PASS] T22 Delivery package precision OK (allows read-only .sc zipfile & zip(), denies ZipFile write)")

        # 23. Anti-hang blocker on unbounded `find /` root crawls (catches 12-min /proc hangs!)
        out_t23a, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t23a", "name": "run_command", "args": {"CommandLine": "PY=$(find / -name 'OCP' -type d 2>/dev/null | head -n1)"}},
        }, pdata)
        out_t23b, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t23b", "name": "run_command", "args": {"CommandLine": "find / -maxdepth 3 -name 'OCP' 2>/dev/null"}},
        }, pdata)
        out_t23c, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t23c", "name": "run_command", "args": {"CommandLine": "git commit -m 'block unbounded find / hangs'"}},
        }, pdata)
        assert out_t23a.get("decision") == "deny" and "cad-studio-occt-venv" in out_t23a.get("reason", ""), f"T23a failed: {out_t23a}"
        assert out_t23b.get("decision") == "allow", f"T23b wrongly blocked bounded find: {out_t23b}"
        assert out_t23c == {"decision": "allow"}, f"T23c false positive on commit message: {out_t23c}"
        print("[PASS] T23 Anti-hang blocker OK (denies unbounded find /, allows -maxdepth 3 & commit messages)")

        # 24. Anti-reuse guard on send_message to a subagent that already hit CRITICAL budget (tier >= 2)
        out_t24a, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t24a", "name": "send_message", "args": {"Recipient": "sub-ctx-1", "Message": "Do 3 more parts"}},
        }, pdata)
        out_t24b, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t24b", "name": "send_message", "args": {"Recipient": "sub-fresh-99", "Message": "Quick follow-up"}},
        }, pdata)
        assert out_t24a.get("decision") == "deny" and "VETO ANTI-TUNNEL SOUS-AGENT" in out_t24a.get("reason", ""), f"T24a failed: {out_t24a}"
        assert out_t24b == {"decision": "allow"}, f"T24b wrongly blocked fresh subagent: {out_t24b}"
        print("[PASS] T24 Anti-reuse guard OK (blocks send_message to tier-2 bloated subagent, allows fresh subagent)")

        # 25. Anti-hang Watchdog: auto-injects NotificationTimeoutSeconds (180s normal, 600s heavy solver)
        #     when omitted on non-daemon scripts, preserves explicit timeouts, skips daemons & GUI & read-only.
        out_t25a, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t25a", "name": "run_command", "args": {"CommandLine": "python3 audit.py"}},
        }, pdata)
        out_t25b, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t25b", "name": "run_command", "args": {"CommandLine": "python3 run_cad_gates.py --project ."}},
        }, pdata)
        out_t25c, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t25c", "name": "run_command", "args": {"CommandLine": "python3 server.py", "IsDaemon": True}},
        }, pdata)
        out_t25d, _ = run_hook({
            **base,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t25d", "name": "run_command", "args": {"CommandLine": "python3 audit.py", "NotificationTimeoutSeconds": 45}},
        }, pdata)
        assert out_t25a == {"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}, f"T25a failed: {out_t25a}"
        assert out_t25b == {"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 600}}, f"T25b failed: {out_t25b}"
        assert out_t25c == {"decision": "allow"}, f"T25c injected timeout on daemon: {out_t25c}"
        assert out_t25d == {"decision": "allow"}, f"T25d overrode explicit timeout: {out_t25d}"
        print("[PASS] T25 Anti-hang Watchdog OK (auto 180s/600s timeout injected, preserves explicit & daemon)")

        # 26. Malformed plan dict safety + SHA-256-bound reviewed_hashes (no false re-trigger on untouched .step re-copy)
        ws26 = os.path.join(tmp, "ws26")
        os.makedirs(ws26, exist_ok=True)
        base26 = {"workspacePaths": [ws26], "cwd": ws26, "conversationId": "conv-t26"}
        step26 = os.path.join(ws26, "Housing_V1.step")
        with open(step26, "w") as f:
            f.write("STEP_T26_V1")
        # Malformed plan where "parts" is a dict (must NOT crash or silently drop dirty step!)
        with open(os.path.join(ws26, "print_manufacturing_plan.json"), "w") as f:
            json.dump({"parts": {"Housing_V1": {"step_file": "Housing_V1.step"}}}, f)
        run_hook({**base26, "hookEventName": "PostToolUse", "toolCall": {"id": "p26", "name": "run_command", "args": {"CommandLine": "python3 export.py"}}}, pdata)
        # Invoke Zebra + Agent #17 while step26 has sha V1
        run_hook({**base26, "hookEventName": "PostToolUse", "toolCall": {"id": "z26", "name": "invoke_subagent", "args": {"TypeName": "cad-expert-zebra-surface"}}}, pdata)
        run_hook({**base26, "hookEventName": "PostToolUse", "toolCall": {"id": "r26", "name": "invoke_subagent", "args": {"TypeName": "cad-workflow-retrospective"}}}, pdata)
        # Fix plan to list AND simulate untouched re-copy (same content/SHA-256, newer mtime!) + cert receipt
        with open(os.path.join(ws26, "print_manufacturing_plan.json"), "w") as f:
            json.dump({"parts": [{"part_id": "Housing_V1", "step_file": "Housing_V1.step", "process": "fdm", "build_axis": "+Z"}]}, f)
        time.sleep(0.05)
        with open(step26, "w") as f:
            f.write("STEP_T26_V1")
        sha26 = hashlib.sha256(b"STEP_T26_V1").hexdigest()
        with open(os.path.join(ws26, ".cad_gates_certified.json"), "w") as f:
            json.dump({"parts": {step26: {"part_id": "Housing_V1", "sha256": sha26, "verdict": "PASS"}}}, f)
        out_t26_ok, _ = run_hook({**base26, "hookEventName": "PreToolUse", "toolCall": {"id": "g26", "name": "run_command", "args": {"CommandLine": "solidcraft Housing_V1.sc"}}}, pdata)
        assert out_t26_ok.get("decision") == "allow", f"T26 false re-trigger on untouched SHA-256: {out_t26_ok}"
        # Now genuinely modify step26 by 1 byte -> MUST block!
        time.sleep(0.05)
        with open(step26, "w") as f:
            f.write("STEP_T26_V2_MODIFIED")
        run_hook({**base26, "hookEventName": "PostToolUse", "toolCall": {"id": "p26b", "name": "run_command", "args": {"CommandLine": "python3 export2.py"}}}, pdata)
        out_t26_blk, _ = run_hook({**base26, "hookEventName": "PreToolUse", "toolCall": {"id": "g26b", "name": "run_command", "args": {"CommandLine": "solidcraft Housing_V1.sc"}}}, pdata)
        assert out_t26_blk.get("decision") == "deny", f"T26 failed to block modified SHA-256: {out_t26_blk}"
        print("[PASS] T26 Malformed plan safety & SHA-256-bound reviewed_hashes OK (zero redundant Zebra re-trigger, blocks real edits)")

        # 27. Stop hook MUST allow pausing at a genuine user CP1 / Option A vs Option B checkpoint
        #     (while PreToolUse SolidCraft GUI launch remains strictly DENIED on the dirty workspace!)
        # Reset conv-t26 waiting_for_subagent via PreInvocation wakeup so Stop actually runs!
        run_hook({**base26, "hookEventName": "PreInvocation", "invocationNum": 0}, pdata)
        cp_tr = os.path.join(tmp, "cp_pause_transcript.jsonl")
        make_transcript(cp_tr, is_subagent=False)
        with open(cp_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 5, "type": "PLANNER_RESPONSE",
                "content": "➡️ Dès que tu me confirmes **Option A** (4 colonnettes tubulaires) ou **Option B** (arches en V), je lance la reconstruction propre !",
            }) + "\n")
        base26_cp = {**base26, "transcriptPath": cp_tr}
        out_t27_stop, _ = run_hook({
            **base26_cp, "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        out_t27_gui, _ = run_hook({
            **base26_cp, "hookEventName": "PreToolUse",
            "toolCall": {"id": "g27", "name": "run_command", "args": {"CommandLine": "solidcraft Housing_V1.sc"}},
        }, pdata)
        assert out_t27_stop == {}, f"T27 wrongly blocked genuine Option A/B checkpoint pause: {out_t27_stop}"
        assert out_t27_gui.get("decision") == "deny", f"T27 leaked GUI launch during checkpoint pause: {out_t27_gui}"
        print("[PASS] T27 Checkpoint pause OK (Stop allows CP1 Option A/B pause, GUI launch stays DENIED)")

        # 28. Stop hook MUST STILL BLOCK delivery claims AND generic polite questions (zero loophole!)
        deliv_tr = os.path.join(tmp, "deliv_claim_transcript.jsonl")
        make_transcript(deliv_tr, is_subagent=False)
        with open(deliv_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 6, "type": "PLANNER_RESPONSE",
                "content": "Option A choisie et livraison complète prête à imprimer ! Tout est certifié.",
            }) + "\n")
        out_t28a, _ = run_hook({
            **base26, "transcriptPath": deliv_tr, "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        polite_tr = os.path.join(tmp, "polite_q_transcript.jsonl")
        make_transcript(polite_tr, is_subagent=False)
        with open(polite_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 7, "type": "PLANNER_RESPONSE",
                "content": "J'ai fini la modification de Housing_V1.step. Dis-moi si tu veux autre chose ?",
            }) + "\n")
        out_t28b, _ = run_hook({
            **base26, "transcriptPath": polite_tr, "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        assert out_t28a.get("decision") == "continue", f"T28a failed to block delivery claim: {out_t28a}"
        assert out_t28b.get("decision") == "continue", f"T28b failed to block generic question: {out_t28b}"
        print("[PASS] T28 Anti-loophole Stop enforcement OK (blocks delivery claims & generic questions)")

        # 29. Zero-FreeCAD runtime guard: denies freecadcmd / FreeCAD AppRun when OCCT venv exists,
        #     allows commit messages or grep mentioning freecadcmd.
        occt_venv = os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python")
        if os.path.exists(occt_venv):
            out_t29a, _ = run_hook({
                **base, "hookEventName": "PreToolUse",
                "toolCall": {"id": "t29a", "name": "run_command", "args": {"CommandLine": "freecadcmd -c \"import Part; print(Part)\""}},
            }, pdata)
            out_t29b, _ = run_hook({
                **base, "hookEventName": "PreToolUse",
                "toolCall": {"id": "t29b", "name": "run_command", "args": {"CommandLine": "/opt/FreeCAD-1.1.4/squashfs-root/AppRun python audit.py"}},
            }, pdata)
            out_t29c, _ = run_hook({
                **base, "hookEventName": "PreToolUse",
                "toolCall": {"id": "t29c", "name": "run_command", "args": {"CommandLine": "git commit -m 'block freecadcmd when occt venv exists'"}},
            }, pdata)
            assert out_t29a.get("decision") == "deny" and "VETO ZÉRO-FREECAD" in out_t29a.get("reason", ""), f"T29a failed: {out_t29a}"
            assert out_t29b.get("decision") == "deny" and "occt_backend" in out_t29b.get("reason", ""), f"T29b failed: {out_t29b}"
            assert out_t29c == {"decision": "allow"}, f"T29c false positive on commit message: {out_t29c}"
            print("[PASS] T29 Zero-FreeCAD runtime guard OK (blocks freecadcmd & FreeCAD AppRun, allows commit messages)")
        else:
            print("[SKIP] T29 (pure-OCCT venv not installed on this host)")

        # 30. Stop hook MUST allow emergency `/compact` handoff pause when parent context >= 150k tokens
        #     (Smart-Zone Tier 2), while STILL blocking `/compact` below 150k!
        crit_tr = os.path.join(tmp, "crit_compact_transcript.jsonl")
        make_transcript(crit_tr, is_subagent=False)
        with open(crit_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 20, "type": "PLANNER_RESPONSE",
                "input_tokens": 5000, "cache_read_tokens": 157000,
                "content": "Pause propre avant le Lot B pour respecter l'alerte Smart-Zone (162k). Exécute `/compact` maintenant.",
            }) + "\n")
        out_t30a, _ = run_hook({
            **base26, "transcriptPath": crit_tr, "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        low_tr = os.path.join(tmp, "low_compact_transcript.jsonl")
        make_transcript(low_tr, is_subagent=False)
        with open(low_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 5, "type": "PLANNER_RESPONSE",
                "input_tokens": 5000, "cache_read_tokens": 55000,
                "content": "Tu peux lancer `/compact` si tu veux.",
            }) + "\n")
        out_t30b, _ = run_hook({
            **base26, "transcriptPath": low_tr, "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        assert out_t30a == {}, f"T30a wrongly blocked 162k Smart-Zone /compact pause: {out_t30a}"
        assert out_t30b.get("decision") == "continue", f"T30b allowed spurious /compact bypass at 60k: {out_t30b}"
        print("[PASS] T30 Smart-Zone 150k /compact pause OK (allows >=150k handoff, blocks <150k loophole)")

        # 31. Autonomous Zero-Context Relay (Tier 3 >= 220k alert + context_relay.py guard_state handover)
        relay_tr = os.path.join(tmp, "relay_220k_transcript.jsonl")
        make_transcript(relay_tr, is_subagent=False)
        with open(relay_tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": 80, "type": "PLANNER_RESPONSE",
                "input_tokens": 5000, "cache_read_tokens": 225000,
            }) + "\n")
        out_t31_alert, _ = run_hook({
            **base26, "transcriptPath": relay_tr, "hookEventName": "PreInvocation", "invocationNum": 0,
        }, pdata)
        assert "RELAIS AUTONOME OBLIGATOIRE" in json.dumps(out_t31_alert, ensure_ascii=False), f"T31a missed 220k tier-3 alert: {out_t31_alert}"
        out_t31_rep, _ = run_hook({
            **base26, "transcriptPath": relay_tr, "hookEventName": "PreInvocation", "invocationNum": 10,
        }, pdata)
        assert "RELAIS AUTONOME OBLIGATOIRE" in json.dumps(out_t31_rep, ensure_ascii=False), f"T31a2 missed 220k tier-3 repeat at inv 10: {out_t31_rep}"
        # Transfer guard_state from conv-t26 -> conv-t31-new (simulating context_relay.py)
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
        import context_relay
        old_pd = os.environ.get("PLUGIN_DATA")
        os.environ["PLUGIN_DATA"] = pdata
        try:
            sp_tr = context_relay.transfer_guard_state([ws26], "conv-t26", "conv-t31-new")
            assert sp_tr is not None, "T31b transfer_guard_state returned None"
        finally:
            if old_pd is None:
                os.environ.pop("PLUGIN_DATA", None)
            else:
                os.environ["PLUGIN_DATA"] = old_pd
        # Old relayed conversation MUST now be allowed to Stop cleanly; NEW 0k relay conversation MUST inherit dirty .step Stop lock!
        out_t31_old_stop, _ = run_hook({
            **base26, "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        out_t31_new_stop, _ = run_hook({
            **base26, "conversationId": "conv-t31-new", "hookEventName": "Stop",
            "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": False,
        }, pdata)
        assert out_t31_old_stop == {}, f"T31c old relayed conv still blocked on Stop: {out_t31_old_stop}"
        assert out_t31_new_stop.get("decision") == "continue", f"T31d new relay conv did NOT inherit dirty .step lock: {out_t31_new_stop}"
        print("[PASS] T31 Autonomous 220k Smart-Zone Relay OK (tier-3 alert, old Stop unlocked, new 0k relay inherits dirty lock)")

        # 32. Deterministic Milestone State & Failure State Injection (milestone_state.py + context_relay.py --state)
        import milestone_state as ms_mod
        ms_json = os.path.join(tmp, "milestones_state.json")
        m1_file = os.path.join(tmp, "Part_M1.step")
        ms_data = {
            "schema_version": "1.0",
            "project": "Generic Housing Assembly",
            "milestones": [
                {"id": "M1", "title": "Primary shell", "status": "pending", "required_files": [m1_file], "min_bytes": 10, "check_cmd": "true"},
                {"id": "M2", "title": "Final assembly", "status": "pending", "required_files": [os.path.join(tmp, "Asm_M2.step")], "min_bytes": 10, "check_cmd": ""},
            ],
            "failure_memory": [],
        }
        ms_mod.save_state(ms_json, ms_data)
        # M1 MUST fail verification while file is missing and auto-log failure_memory
        ok_fail, rep_fail = ms_mod.verify_milestone(ms_data, "M1")
        assert not ok_fail and ms_data["milestones"][0]["status"] != "done", f"T32a wrongly marked missing M1 done: {rep_fail}"
        assert len(ms_data["failure_memory"]) == 1, f"T32b did not auto-record failure_memory: {ms_data}"
        # Deduplicated Failure State Injection
        ms_mod.record_failure_entry(ms_data, "M2", "Flat mid-air bevel failed DFM", "Anchor every ramp at <= 45 deg")
        ms_mod.record_failure_entry(ms_data, "M2", "Flat mid-air bevel failed DFM", "Anchor every ramp at <= 45 deg")
        assert ms_data["failure_memory"][-1]["count"] == 2, f"T32c failure_memory deduplication failed: {ms_data['failure_memory']}"
        # Now write M1 deliverable -> verify MUST succeed and record SHA-256
        with open(m1_file, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* Verified M1 shell */")
        ok_pass, rep_pass = ms_mod.verify_milestone(ms_data, "M1", summary="Shell verified")
        ms_mod.save_state(ms_json, ms_data)
        assert ok_pass and ms_data["milestones"][0]["status"] == "done" and "sha256" in str(rep_pass), f"T32d failed verify pass: {rep_pass}"
        # Bookends brief MUST show 1/2 DONE, M2 active, and DO NOT REPEAT rule
        brief_txt = ms_mod.render_bookends_brief(ms_json)
        assert "1/2 DONE" in brief_txt and "`M2`" in brief_txt and "MÉMOIRE D'ÉCHECS" in brief_txt and "×2" in brief_txt, f"T32e bad brief:\n{brief_txt}"
        print("[PASS] T32 Deterministic Milestone State & Failure Memory OK (verify gate, dedup failure injection, Bookends brief)")

        # 33. v3.6.1 Tighter Subagent Enforcement (every 5 calls, repeat Tier-2 stop, deny nested spawn)
        #     + Anti-tamper precision (allow benign .md log mention of guard_state, block real delete/write)
        out_t33a, _ = run_hook({**sub_ctx, "hookEventName": "PreInvocation", "invocationNum": 35}, pdata)
        assert "BUDGET SOUS-AGENT CRITIQUE (2/2)" in json.dumps(out_t33a), f"T33a missed 5-call Tier-2 repeat: {out_t33a}"
        out_t33b, _ = run_hook({
            **sub_ctx, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t33b", "name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Helper"}},
        }, pdata)
        assert out_t33b.get("decision") == "deny" and "VETO BUDGET SOUS-AGENT CRITIQUE" in out_t33b.get("reason", ""), f"T33b allowed Tier-2 nested spawn: {out_t33b}"
        out_t33c, _ = run_hook({
            **base, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t33c", "name": "run_command", "args": {"CommandLine": "cat >> audit_log.md << 'EOF'\nNote: guard_state transferred cleanly\nEOF"}},
        }, pdata)
        assert out_t33c.get("decision") == "allow", f"T33c false positive on .md log append mentioning guard_state: {out_t33c}"
        out_t33d, _ = run_hook({
            **base, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t33d", "name": "run_command", "args": {"CommandLine": "rm -rf ~/.cache/cad-engineering-studio/guard_state/"}},
        }, pdata)
        assert out_t33d.get("decision") == "deny", f"T33d failed to block rm -rf guard_state: {out_t33d}"
        print("[PASS] T33 Tighter 5-call subagent Tier-2 repeat, nested spawn VETO & .md log anti-tamper precision OK")

        # 34. v3.6.1 Anti-OOM RAM & SolidCraft MCP Leak Guard + `.sc` Sketch Hygiene (`fix>1` & `cstr=0`)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import cad_workflow_guard as guard_mod
        ram_state = {"conv_state": {}}
        m_ok, ch_ok = guard_mod.evaluate_ram_guard(ram_state, "c-ram", 1000.0, sample={"avail_pct": 35.0, "avail_mib": 11000, "total_mib": 30880, "mcp_rss_gib": 1.2, "mcp_pid": "100"})
        assert m_ok == [] and not ch_ok, f"T34a false positive on healthy RAM: {m_ok}"
        m_leak, ch_leak = guard_mod.evaluate_ram_guard(ram_state, "c-ram", 1000.0, sample={"avail_pct": 14.1, "avail_mib": 4350, "total_mib": 30880, "mcp_rss_gib": 9.85, "mcp_pid": "677571"})
        assert ch_leak and len(m_leak) == 1 and "solidcraft --cli run" in m_leak[0] and "9.85 GiB" in m_leak[0], f"T34b missed RAM/MCP leak alert: {m_leak}"
        m_dup, _ = guard_mod.evaluate_ram_guard(ram_state, "c-ram", 1060.0, sample={"avail_pct": 14.1, "avail_mib": 4350, "total_mib": 30880, "mcp_rss_gib": 9.85, "mcp_pid": "677571"})
        assert m_dup == [], f"T34c failed cooldown deduplication: {m_dup}"

        import zipfile
        import run_cad_gates as gates_mod
        syn_sc = os.path.join(tmp, "Synth_Quality.sc")
        doc_payload = {
            "features": [
                {"id": 1, "name": "MS1_Clean", "suppressed": False, "sketch": {"points": [{"fixed": True}, {"fixed": False}], "curves": [{}, {}], "constraints": [{"type": "horizontal"}]}},
                {"id": 2, "name": "MS2_BadFix", "suppressed": False, "sketch": {"points": [{"fixed": True}, {"fixed": True}, {"fixed": True}], "curves": [{}, {}], "constraints": [{"type": "coincident"}]}},
                {"id": 3, "name": "SK_Unconstrained", "suppressed": False, "sketch": {"points": [{"fixed": True}], "curves": [{}, {}, {}, {}], "constraints": []}},
            ]
        }
        with zipfile.ZipFile(syn_sc, "w") as zf:
            zf.writestr("document.json", json.dumps(doc_payload))
        q = gates_mod.inspect_sc_quality(syn_sc)
        assert q and q["features"] == 3 and q["sketches"] == 3, f"T34d bad counts: {q}"
        assert q["excess_fix"] == [("MS2_BadFix", 3, 0)], f"T34e missed excess_fix: {q}"
        assert q["unconstrained"] == [("SK_Unconstrained", 4)], f"T34f missed unconstrained cstr=0: {q}"
        print("[PASS] T34 Anti-OOM RAM/MCP Leak Guard & .sc Sketch Hygiene (fix>1, cstr=0) OK")

        # 35. v4.0.0 Anti-Cheat DFM Contract Lock on `print_manufacturing_plan.json`
        plan_t35 = os.path.join(tmp, "print_manufacturing_plan.json")
        clean_plan = json.dumps({
            "parts": [{"part_id": "Wing_Shell", "process": "SLA", "build_axis": "+Y", "supports_policy": "ZERO_SUPPORT"}]
        })
        out_t35_init, _ = run_hook({
            **base, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t35a", "name": "write_file", "args": {"Path": plan_t35, "Content": clean_plan}},
        }, pdata)
        assert out_t35_init.get("decision") == "allow", f"T35a blocked clean Phase-1 plan init: {out_t35_init}"
        with open(plan_t35, "w", encoding="utf-8") as f:
            f.write(clean_plan)
        # Attempt 1: weaken ZERO_SUPPORT -> MINIMAL_INTERNAL_SUPPORTS via edit_file -> HARD DENY!
        out_t35_weak, _ = run_hook({
            **base, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t35b", "name": "edit_file", "args": {
                "Path": plan_t35,
                "Target": '"supports_policy": "ZERO_SUPPORT"',
                "Replacement": '"supports_policy": "MINIMAL_INTERNAL_SUPPORTS"',
            }},
        }, pdata)
        assert out_t35_weak.get("decision") == "deny" and "VETO ANTI-TRICHE" in out_t35_weak.get("reason", ""), f"T35b allowed supports_policy weakening: {out_t35_weak}"
        # Attempt 2: inject allow_floating_islands: true via write_file -> HARD DENY!
        cheat_plan = json.dumps({
            "parts": [{"part_id": "Wing_Shell", "process": "SLA", "build_axis": "+Y", "supports_policy": "ZERO_SUPPORT", "allow_floating_islands": True}]
        })
        out_t35_cheat, _ = run_hook({
            **base, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t35c", "name": "write_file", "args": {"Path": plan_t35, "Content": cheat_plan}},
        }, pdata)
        assert out_t35_cheat.get("decision") == "deny" and "allow_floating_islands" in out_t35_cheat.get("reason", ""), f"T35c allowed allow_floating_islands bypass: {out_t35_cheat}"
        # Attempt 3: shell mutation adding allow_floating_islands -> HARD DENY!
        out_t35_sh, _ = run_hook({
            **base, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t35d", "name": "run_command", "args": {
                "CommandLine": "python3 -c \"open('print_manufacturing_plan.json','w').write('allow_floating_islands')\""
            }},
        }, pdata)
        assert out_t35_sh.get("decision") == "deny", f"T35d allowed shell plan bypass: {out_t35_sh}"
        # Attempt 4: explicit human approval in lastUserInput (including natural French phrasing) -> ALLOWED!
        out_t35_ok, _ = run_hook({
            **base, "lastUserInput": "ok petits supports externes sur cette pièce", "hookEventName": "PreToolUse",
            "toolCall": {"id": "t35e", "name": "edit_file", "args": {
                "Path": plan_t35,
                "Target": '"supports_policy": "ZERO_SUPPORT"',
                "Replacement": '"supports_policy": "MINIMAL_INTERNAL_SUPPORTS"',
            }},
        }, pdata)
        assert out_t35_ok.get("decision") == "allow", f"T35e blocked explicit human plan update: {out_t35_ok}"
        print("[PASS] T35 Anti-Cheat DFM Contract Lock on print_manufacturing_plan.json OK (blocks relaxation/bypass, allows init & human override)")

        # 36. v4.0.0 Adaptive Complexity & Semantic Anti-Patch Audit (no dumb 80 cap on clean aero wings!)
        aero_sc = os.path.join(tmp, "Aero_Clean_110.sc")
        aero_feats = [
            {"id": i, "name": f"MS{i}_Master", "type": "sketch", "suppressed": False,
             "sketch": {"points": [{"fixed": True}], "curves": [{}, {}], "constraints": [{"type": "horizontal"}]}}
            for i in range(1, 5)
        ] + [
            {"id": 10, "name": "Loft_Outer", "type": "loft", "suppressed": False},
            {"id": 11, "name": "Loft_Inner", "type": "loft", "suppressed": False},
        ] + [
            {"id": 20 + k, "name": f"Warren_Rib_{k}", "type": "extrude", "suppressed": False}
            for k in range(104)
        ]
        with zipfile.ZipFile(aero_sc, "w") as zf:
            zf.writestr("document.json", json.dumps({"features": aero_feats}))
        qa = gates_mod.inspect_sc_quality(aero_sc)
        assert qa["features"] == 110 and qa["complexity_tier"] == "complex_aero" and qa["recommended_max_features"] == 160, f"T36a failed adaptive aero tier: {qa}"
        assert qa["raw_boxes"] == 0 and qa["patch_named"] == 0, f"T36b false positive patch detection: {qa}"

        patch_sc = os.path.join(tmp, "Patch_Pile.sc")
        patch_feats = [{"id": k, "name": f"Cut_Fix_{k}", "type": "box", "suppressed": False} for k in range(9)]
        with zipfile.ZipFile(patch_sc, "w") as zf:
            zf.writestr("document.json", json.dumps({"features": patch_feats}))
        qp = gates_mod.inspect_sc_quality(patch_sc)
        assert qp["raw_boxes"] == 9 and qp["patch_named"] == 9, f"T36c missed patch pileup: {qp}"
        print("[PASS] T36 Adaptive Complexity & Semantic Anti-Patch Audit OK (complex_aero=160 clean, raw patch boxes flagged)")

        # 37. v4.1.0 Generic Forensic Auditor (`cad_forensic_audit.py`) & Gate-0 Anti-Bypass in `run_cad_gates.py`
        import cad_forensic_audit as fa_mod
        fa_dir = os.path.join(tmp, "proj_forensic_t37")
        os.makedirs(fa_dir, exist_ok=True)
        bad_plan_p = os.path.join(fa_dir, "print_manufacturing_plan.json")
        with open(bad_plan_p, "w", encoding="utf-8") as f:
            json.dump({"parts": [{"part_id": "Shell_A", "step_file": "Shell_A.step", "process": "SLA", "build_axis": "+Y", "supports_policy": "MINIMAL_INTERNAL_SUPPORTS", "allow_floating_islands": True}]}, f)
        pv_bad, _ = fa_mod.audit_plan_bypasses(fa_dir)
        assert len(pv_bad) == 1 and "UNAPPROVED_DFM_PLAN_BYPASS" in pv_bad[0], f"T37a missed unapproved bypass: {pv_bad}"
        ok_g0, rep_g0 = gates_mod.run_dfm_gate(fa_dir, bad_plan_p, json.load(open(bad_plan_p))["parts"], None)
        assert (not ok_g0) and "UNAPPROVED_DFM_PLAN_BYPASS" in str(rep_g0), f"T37b run_cad_gates Gate 0 did NOT VETO unapproved bypass: {rep_g0}"
        # With clean ZERO_SUPPORT plan -> 0 vetoes!
        with open(bad_plan_p, "w", encoding="utf-8") as f:
            json.dump({"parts": [{"part_id": "Shell_A", "step_file": "Shell_A.step", "process": "SLA", "build_axis": "+Y", "supports_policy": "ZERO_SUPPORT"}]}, f)
        pv_ok, _ = fa_mod.audit_plan_bypasses(fa_dir)
        assert pv_ok == [], f"T37c false positive on clean ZERO_SUPPORT plan: {pv_ok}"
        print("[PASS] T37 Generic Forensic Auditor & run_cad_gates Gate-0 Anti-Bypass VETO OK")

        # 38. v4.2.0 Self-Learning CAD ETA Estimator (`cad_eta_learner.py` + passive subagent Stop hook)
        #     & `context_relay.py v1.2.0` default auto-archive / safe ancestor-pruning flags
        import cad_eta_learner as eta_mod
        eta_store = os.path.join(pdata, "telemetry", "task_timings.jsonl")
        assert eta_mod.classify_operation("cad-builder-classA-surface", "Loft wing shell") == "build_3d_aero"
        assert eta_mod.classify_operation("cad-builder-harness-plumbing", "Twisted wiring") == "harness_plumbing_3d"
        assert eta_mod.classify_operation("cad-expert-zebra-surface", "Visual check") == "audit_visual_gate4"
        assert eta_mod.classify_operation("", "Refonte fuselage V2 (ZERO_SUPPORT DFM v2.0 RC=0)") == "build_3d_aero"
        assert eta_mod.classify_operation("", "Re-swap assemblage final + DFA") == "master_assembly"
        # Record synthetic samples + duplicate ID deduplication
        assert eta_mod.record_observation("build_3d_aero", 600.0, agent_type="cad-builder-classA-surface", steps=45, obs_id="t38-1", store_path=eta_store)
        assert eta_mod.record_observation("build_3d_aero", 900.0, agent_type="cad-builder-classA-surface", steps=60, obs_id="t38-2", store_path=eta_store)
        assert eta_mod.record_observation("build_3d_aero", 9999.0, agent_type="cad-builder-classA-surface", steps=99, obs_id="t38-2", store_path=eta_store)  # dup id ignored on load
        assert not eta_mod.record_observation("build_3d_aero", 2.0, store_path=eta_store)  # noise < 5s ignored
        obs_t38 = eta_mod.load_observations(eta_store)
        assert len(obs_t38) == 2, f"T38a dedup failed: {obs_t38}"
        st_t38 = eta_mod.compute_category_stats(obs_t38)
        assert st_t38["build_3d_aero"]["n"] == 2 and st_t38["build_3d_aero"]["confidence"] == "MEDIUM", f"T38b bad stats: {st_t38['build_3d_aero']}"
        plan_t38 = eta_mod.estimate_plan([("Wing shell", "build_3d_aero"), ("DFM gates", "audit_dfm_dfa_gates")], store_path=eta_store)
        assert plan_t38["tasks_count"] == 2 and plan_t38["total_range_min"][0] <= plan_t38["total_p50_min"] <= plan_t38["total_range_min"][1], f"T38c bad estimate: {plan_t38}"
        # Test passive < 1 ms subagent ETA hook via PostToolUse(invoke_subagent) + subagent Stop
        sub_t38_cid = "11111111-2222-3333-4444-555555555555"
        run_hook({
            **base, "hookEventName": "PostToolUse",
            "toolCall": {"id": "t38-inv", "name": "invoke_subagent", "args": {"TypeName": "cad-builder-cots", "Role": "Bearing COTS", "Model": "flash"}},
            "result": json.dumps({"conversationId": sub_t38_cid}),
        }, pdata)
        # Backdate sub_start_ts by 120s in guard_state so passive Stop records a valid 120s observation
        st_path_t38 = guard_mod.get_state_path([ws])
        old_pd38 = os.environ.get("PLUGIN_DATA")
        os.environ["PLUGIN_DATA"] = pdata
        try:
            st_path_t38 = guard_mod.get_state_path([ws])
            st_obj38 = guard_mod.load_state(st_path_t38)
            st_obj38["conv_state"][sub_t38_cid]["sub_start_ts"] = time.time() - 120.0
            guard_mod.save_state(st_path_t38, st_obj38)
        finally:
            if old_pd38 is None:
                os.environ.pop("PLUGIN_DATA", None)
            else:
                os.environ["PLUGIN_DATA"] = old_pd38
        out_t38_stop, _ = run_hook({
            **base, "conversationId": sub_t38_cid, "transcriptPath": sub_ctx_tr,
            "hookEventName": "Stop", "terminationReason": "NO_TOOL_CALL",
        }, pdata)
        assert out_t38_stop == {}, f"T38d subagent Stop should not block: {out_t38_stop}"
        obs_after = eta_mod.load_observations(eta_store)
        sub_obs = [r for r in obs_after if r.get("id") == f"sub:{sub_t38_cid}"]
        assert len(sub_obs) == 1 and sub_obs[0]["category"] == "cots_reconstruction" and 110.0 <= sub_obs[0]["duration_sec"] <= 140.0, f"T38e passive subagent Stop ETA not logged: {obs_after}"
        # Verify context_relay.py v1.2.0 help exposes --keep-old and --no-prune-ancestors
        cr_help = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "context_relay.py"), "--help"], capture_output=True, text=True, check=True).stdout
        assert "--keep-old" in cr_help and "--no-prune-ancestors" in cr_help, f"T38f missing v1.2.0 relay flags: {cr_help}"
        print("[PASS] T38 Self-Learning CAD ETA Estimator (passive Stop hook + Bayesian RSS) & Relay Auto-Cleanup Flags OK")

        # 39. v4.3.0 Per-Part Structural Feature Counter (fillet/chamfer/construction_plane EXCLUDED + dissociated multi-part `.sc` cap!)
        fin_sc = os.path.join(tmp, "Part_With_Fillets_And_Planes.sc")
        fin_feats = (
            [{"id": i, "name": f"Plane_{i}", "type": "construction_plane", "suppressed": False} for i in range(15)]
            + [{"id": 100 + i, "name": f"Extrude_{i}", "type": "extrude", "suppressed": False} for i in range(85)]
            + [{"id": 200 + i, "name": f"Fillet_{i}", "type": "fillet", "suppressed": False} for i in range(30)]
            + [{"id": 300 + i, "name": f"Chamfer_{i}", "type": "chamfer", "suppressed": False} for i in range(15)]
        )
        with zipfile.ZipFile(fin_sc, "w") as zf:
            zf.writestr("document.json", json.dumps({"features": fin_feats}))
        qf = gates_mod.inspect_sc_quality(fin_sc)
        assert qf["features"] == 145 and qf["finish_features"] == 45 and qf["construction_features"] == 15, f"T39a bad finish/plane split: {qf}"
        assert qf["structural_features"] == 85 and qf["structural_per_part"] == 85.0 <= qf["recommended_max_per_part"], f"T39b fillets wrongly penalized: {qf}"

        multi_sc = os.path.join(tmp, "MultiBody_4Parts.sc")
        mb_feats = (
            [{"id": i, "name": f"MS{i}_Master", "type": "sketch", "suppressed": False,
              "sketch": {"points": [{"fixed": True}], "curves": [{}, {}], "constraints": [{"type": "horizontal"}]}} for i in range(1, 5)]
            + [{"id": 10 + i, "name": f"Loft_{i}", "type": "loft", "suppressed": False} for i in range(3)]
            + [{"id": 20 + i, "name": f"Rib_{i}", "type": "extrude", "suppressed": False} for i in range(213)]
            + [{"id": 300 + i, "name": f"Fillet_{i}", "type": "fillet", "suppressed": False} for i in range(40)]
        )
        with zipfile.ZipFile(multi_sc, "w") as zf:
            zf.writestr("document.json", json.dumps({"features": mb_feats, "bodies": ["A", "B", "C", "D"]}))
        qmb = gates_mod.inspect_sc_quality(multi_sc)
        assert qmb["parts_in_sc"] == 4 and qmb["structural_features"] == 220 and qmb["structural_per_part"] == 55.0, f"T39c bad per-part counter: {qmb}"
        assert qmb["structural_per_part"] <= qmb["recommended_max_per_part"] == 160, f"T39d multi-part should pass per-part: {qmb}"
        print("[PASS] T39 Per-Part Structural Feature Counter OK (fillets/chamfers/planes excluded, 1 counter = 1 part)")

        # 40. v4.3.0 Agent #18 Industrial Finish routing + Incremental Per-Part SolidCraft Vulkan Delivery
        out_t40_tier, _ = run_hook({
            **base, "modelName": "gemini-3-flash", "hookEventName": "PreToolUse",
            "toolCall": {"id": "t40a", "name": "invoke_subagent", "args": {"TypeName": "cad-builder-industrial-finish", "Role": "Finish"}},
        }, pdata)
        assert out_t40_tier.get("overwrite", {}).get("Model") == "pro", f"T40a Agent #18 not upgraded to pro: {out_t40_tier}"

        # Create workspace with Part_A (certified/clean) and Part_B (dirty uncertified)
        ws40 = os.path.join(tmp, "proj_t40")
        os.makedirs(ws40, exist_ok=True)
        part_a_step = os.path.join(ws40, "06_Part_A.step")
        part_b_step = os.path.join(ws40, "05_Part_B.step")
        with open(part_a_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* Part A certified */")
        # Backdate Part_A by 60s so it is untouched/clean while Part_B is freshly modified
        old_t = time.time() - 60.0
        os.utime(part_a_step, (old_t, old_t))
        with open(os.path.join(ws40, "print_manufacturing_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": [
                {"part_id": "Part_A", "step_file": "06_Part_A.step", "sc_file": "06_Part_A.sc", "process": "SLA", "build_axis": "+Y", "supports_policy": "ZERO_SUPPORT"},
                {"part_id": "Part_B", "step_file": "05_Part_B.step", "sc_file": "05_Part_B.sc", "process": "SLA", "build_axis": "-X", "supports_policy": "ZERO_SUPPORT"},
            ]}, f)
        base40 = {**base, "conversationId": "conv-t40", "workspacePaths": [ws40], "cwd": ws40}
        # Mark ONLY Part_B dirty by writing it between PreToolUse and PostToolUse
        run_hook({**base40, "hookEventName": "PreToolUse", "toolCall": {"id": "t40b", "name": "run_command", "args": {"CommandLine": "python3 build_b.py"}}}, pdata)
        with open(part_b_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* Part B dirty */")
        run_hook({**base40, "hookEventName": "PostToolUse", "toolCall": {"id": "t40b", "name": "run_command", "args": {"CommandLine": "python3 build_b.py"}}}, pdata)
        # Opening CLEAN certified Part_A.sc in SolidCraft Vulkan MUST be ALLOWED!
        out_t40_a, _ = run_hook({
            **base40, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t40c", "name": "run_command", "args": {"CommandLine": f"solidcraft {os.path.join(ws40, '06_Part_A.sc')}"}},
        }, pdata)
        assert out_t40_a.get("decision") == "allow", f"T40b blocked certified Part_A incremental Vulkan preview: {out_t40_a}"
        # Opening DIRTY Part_B.sc MUST stay HARD-DENIED!
        out_t40_b, _ = run_hook({
            **base40, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t40d", "name": "run_command", "args": {"CommandLine": f"solidcraft {os.path.join(ws40, '05_Part_B.sc')}"}},
        }, pdata)
        assert out_t40_b.get("decision") == "deny", f"T40c allowed dirty Part_B preview: {out_t40_b}"
        # Opening full Assemblage_Complet.sc while Part_B is dirty MUST stay HARD-DENIED!
        out_t40_asm, _ = run_hook({
            **base40, "hookEventName": "PreToolUse",
            "toolCall": {"id": "t40e", "name": "run_command", "args": {"CommandLine": f"solidcraft {os.path.join(ws40, 'Assemblage_Complet.sc')}"}},
        }, pdata)
        assert out_t40_asm.get("decision") == "deny", f"T40d allowed global assembly while Part_B dirty: {out_t40_asm}"
        print("[PASS] T40 Agent #18 Industrial Finish Routing & Incremental Per-Part Vulkan Delivery OK")

        # 41. v4.3.2 Razor-Blade Probe (`dfm_geometry_auditor v2.1.0`) & Unconstrained Complex Secondary Sketch VETO
        cpx_sk_sc = os.path.join(tmp, "Complex_Unconstrained_Sk.sc")
        with zipfile.ZipFile(cpx_sk_sc, "w") as zf:
            zf.writestr("document.json", json.dumps({"features": [
                {"id": 1, "name": "Sk_Rails_Bad", "type": "sketch", "suppressed": False,
                 "sketch": {"points": [{"fixed": True}], "curves": [{}, {}, {}, {}, {}, {}, {}], "constraints": []}},
            ]}))
        qcpx = gates_mod.inspect_sc_quality(cpx_sk_sc)
        assert qcpx["unconstrained"] == [("Sk_Rails_Bad", 7)], f"T41a missed complex unconstrained sketch: {qcpx}"
        # Verify dfm_geometry_auditor.py v2.1.0 exposes razor_blade_ray & WARN-MARGIN-TIGHT
        dfm_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "dfm_geometry_auditor.py"), encoding="utf-8").read()
        assert "razor_blade_ray" in dfm_src and "WARN-MARGIN-TIGHT" in dfm_src and "razor_margin_min = 0.25" in dfm_src, "T41b missing v2.1.0 razor probe / tight-margin guard"
        print("[PASS] T41 Razor-Blade Probe (0.25mm margin), Tight-Margin Warning & Complex Unconstrained Sketch Guard OK")

        # 42. v4.4.0 Zero-Legacy Law: 100% Constrained Sketches VETO (cstr=0 AND exact 2D est_dof>0),
        #     Machete Rework Detector, Zero Legacy Bypasses & Stale Rubber-Stamp Ledger VETO
        machete_sc = os.path.join(tmp, "Machete_Legacy_Part.sc")
        m_feats = (
            [{"id": 1, "name": "MS1_Clean_0DOF", "type": "sketch", "suppressed": False,
              "sketch": {
                  "points": [{"fixed": True}, {"fixed": False}, {"fixed": False}],
                  "curves": [{"type": "line"}, {"type": "circle"}],
                  "constraints": [{"type": "distance_x"}, {"type": "distance_y"}, {"type": "horizontal"}, {"type": "distance_x"}, {"type": "diameter"}],
              }}]
            + [{"id": 2 + i, "name": f"Cut_Bay_Chop_{i}", "type": "extrude", "operation": "cut", "suppressed": False} for i in range(12)]
            + [{"id": 20 + i, "name": f"Extrude_Body_{i}", "type": "extrude", "suppressed": False} for i in range(12)]
            + [{"id": 50, "name": "Sk_Secondary_Bad", "type": "sketch", "suppressed": False,
                "sketch": {"points": [{"fixed": True}], "curves": [{"type": "circle"}], "constraints": []}}]
            + [{"id": 51, "name": "Sk_Partial_OpenDOF", "type": "sketch", "suppressed": False,
                "sketch": {
                    "points": [{"fixed": True}, {"fixed": False}, {"fixed": False}, {"fixed": False}, {"fixed": False}],
                    "curves": [{"type": "line"}, {"type": "line"}, {"type": "arc"}],
                    "constraints": [{"type": "coincident"}],
                }}]
            + [{"id": 52, "name": "Join_H1H2_Boss_Late", "type": "extrude", "operation": "join", "suppressed": False}]
        )
        with zipfile.ZipFile(machete_sc, "w") as zf:
            zf.writestr("document.json", json.dumps({"features": m_feats}))
            zf.writestr("cache/model.json", json.dumps({"model": {
                "model_bodies": [{"name": "MainPart"}, {"name": "MainPart (1)"}],
                "states": [{"bodies": [[0, 1], [1, 1]]}],
            }}))
        qm = gates_mod.inspect_sc_quality(machete_sc)
        assert qm["unconstrained"] == [("Sk_Secondary_Bad", 1)], f"T42a missed secondary unconstrained sketch: {qm}"
        assert qm["dof_open"] == [("Sk_Partial_OpenDOF", 5)], f"T42b missed exact 2D est_dof=5 on partial sketch (and 0 false positive on MS1_Clean_0DOF): {qm}"
        assert qm["detached_split_bodies"] == ["MainPart (1)"], f"T42b2 missed detached split body in cache/model.json: {qm}"
        assert qm["late_joins_after_cuts"] == ["Join_H1H2_Boss_Late"], f"T42c missed late Cut->Join rework: {qm}"
        assert qm["machete_zone_overcuts"].get("bay") == 12, f"T42d missed zone overcut machete: {qm}"
        # Forensic auditor MUST VETO unconstrained sketches, open DOF, machete rework, legacy_sketch_ok (even w/ waiver), AND stale prev_verdict ledger!
        fa42 = os.path.join(tmp, "proj_t42")
        os.makedirs(fa42, exist_ok=True)
        shutil.copy2(machete_sc, os.path.join(fa42, "Machete_Legacy_Part.sc"))
        with open(os.path.join(fa42, "print_manufacturing_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": [{"part_id": "Machete", "step_file": "M.step", "legacy_sketch_ok": True, "human_approved_waiver": True}]}, f)
        with open(os.path.join(fa42, "cad_review_ledger.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": {"Machete": {"visual_surface": {"verdict": "PASS", "prev_verdict": "PASS", "renders_inspected": ["old.png"]}}}}, f)
        pv42, _ = fa_mod.audit_plan_bypasses(fa42)
        assert any("LEGACY_BYPASS_FORBIDDEN" in v for v in pv42), f"T42e failed to forbid legacy_sketch_ok: {pv42}"
        _, scv42, _, _ = fa_mod.audit_project_sc_files(fa42)
        assert any("SC_UNCONSTRAINED_SKETCHES" in v for v in scv42) and any("SC_OPEN_DOF" in v for v in scv42) and any("SC_MACHETE_REWORK" in v for v in scv42), f"T42f forensic missed sketch/dof/machete VETO: {scv42}"
        lv42 = fa_mod.audit_review_ledger_integrity(fa42)
        assert any("STALE_RUBBERSTAMP_LEDGER" in v for v in lv42), f"T42g forensic missed stale prev_verdict rubber-stamp: {lv42}"
        # Verify Top-Down escalation banner & DETACHED_DEBRIS_SOLIDS VETO in gate scripts
        for sfn in ("run_cad_gates.py", "dfm_geometry_auditor.py", "dfa_fastener_access_auditor.py"):
            ssrc = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", sfn), encoding="utf-8").read()
            assert "TOP-DOWN" in ssrc and "MACHETTE" in ssrc, f"T42h missing Top-Down zero-machete escalation banner in {sfn}"
        dfm_v22 = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "dfm_geometry_auditor.py"), encoding="utf-8").read()
        assert "DETACHED_DEBRIS_SOLIDS" in dfm_v22 and "allow_multi_solid" in dfm_v22, "T42i missing DETACHED_DEBRIS_SOLIDS single-solid VETO in DFM v2.2.0"
        print("[PASS] T42 Zero-Legacy & Top-Down Escalation OK (100% 0-DOF sketches, machete VETO, legacy_* forbidden, rubber-stamp VETO, DETACHED_DEBRIS_SOLIDS VETO, Top-Down VETO banners)")

        # 43. v5.0.1 Spec Lock, Decision Rationale (Pourquoi) & CR Ticketing (`cad_spec_manager.py`), CR Veto in Gates/Forensic,
        #     OCCT Extraction Path & Fastener Protrusion Checks (`dfa_fastener_access_auditor v1.6.0`),
        #     AGENTS.md < 4096 bytes & zero project-name leaks
        scripts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
        spec_mgr = os.path.join(scripts_dir, "cad_spec_manager.py")
        forensic_sc = os.path.join(scripts_dir, "cad_forensic_audit.py")
        gates_sc = os.path.join(scripts_dir, "run_cad_gates.py")
        ws43 = os.path.join(tmp, "proj_t43")
        sub43 = os.path.join(ws43, "module_a")
        os.makedirs(sub43, exist_ok=True)

        # 43a. Retro-compatible: no specs/ -> EXIT 0
        p0 = subprocess.run([sys.executable, spec_mgr, "check", "--workspace", ws43, "--json"], capture_output=True, text=True)
        assert p0.returncode == 0 and json.loads(p0.stdout)["status"] == "NO_SPECS", f"T43a retro-compat failed: {p0.returncode} {p0.stdout} {p0.stderr}"

        # 43b. init-spec + add-cr (with & without --rationale) -> check EXIT 2 until VERIFIED_3D / CLOSED
        p_init = subprocess.run([sys.executable, spec_mgr, "init-spec", "--workspace", ws43, "--part", "CoverPlate", "--version", "v1", "--summary", "Generic cover"], capture_output=True, text=True)
        spec_cp_path = os.path.join(ws43, "specs", "SPEC_CoverPlate.md")
        assert p_init.returncode == 0 and os.path.isfile(spec_cp_path), f"T43b init-spec failed: {p_init.stdout} {p_init.stderr}"
        spec_cp_txt = open(spec_cp_path, encoding="utf-8").read()
        assert "| Ticket | Exigence Verrouillée | Pourquoi (décision) | Test Déterministe |" in spec_cp_txt, f"T43b missing Pourquoi column in SPEC template: {spec_cp_txt}"
        p_add1 = subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws43, "--part", "CoverPlate", "--title", "Straight gasket wall", "--impact", "FULL_REBUILD", "--test", "0 deg slope check", "--rationale", "Slope pushes cord out under clamp"], capture_output=True, text=True)
        assert p_add1.returncode == 0 and "CR-001" in p_add1.stdout, f"T43b add-cr1 failed: {p_add1.stdout} {p_add1.stderr}"
        p_add2 = subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws43, "--part", "BracketMount", "--title", "Flush bolt head", "--impact", "TARGETED", "--test", "protrusion <= 0.15 mm"], capture_output=True, text=True)
        assert p_add2.returncode == 0 and "CR-002" in p_add2.stdout, f"T43b add-cr2 failed: {p_add2.stdout} {p_add2.stderr}"
        cr_doc_b = json.load(open(os.path.join(ws43, "specs", "CHANGE_REQUESTS.json"), encoding="utf-8"))
        assert cr_doc_b["tickets"][0]["rationale"] == "Slope pushes cord out under clamp", f"T43b rationale missing on CR-001: {cr_doc_b}"
        assert cr_doc_b["tickets"][1]["rationale"] == "", f"T43b default empty rationale missing on CR-002: {cr_doc_b}"
        p_chk_open = subprocess.run([sys.executable, spec_mgr, "check", "--workspace", ws43], capture_output=True, text=True)
        assert p_chk_open.returncode == 2 and "CR-001" in p_chk_open.stdout and "MISSING_SPEC:BracketMount" in p_chk_open.stdout, f"T43b check should veto open CR & missing spec: {p_chk_open.returncode} {p_chk_open.stdout}"

        # 43c. Forensic audit & run_cad_gates detect parent/current specs/CHANGE_REQUESTS.json -> OPEN_CHANGE_REQUESTS_VETO (EXIT 2)
        with open(os.path.join(ws43, "print_manufacturing_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": []}, f)
        p_fa = subprocess.run([sys.executable, forensic_sc, "--project", sub43], capture_output=True, text=True)
        assert p_fa.returncode == 2 and "OPEN_CHANGE_REQUESTS_VETO" in p_fa.stdout and "CR-001" in p_fa.stdout, f"T43c forensic failed to veto parent CR: {p_fa.returncode} {p_fa.stdout}"
        p_rg = subprocess.run([sys.executable, gates_sc, "--project", ws43, "--skip-cots"], capture_output=True, text=True)
        assert p_rg.returncode == 2 and "OPEN_CHANGE_REQUESTS_VETO" in p_rg.stdout and "CR-001" in p_rg.stdout, f"T43c run_cad_gates failed to veto open CR: {p_rg.returncode} {p_rg.stdout}"

        # 43d. Close specs + verify tickets -> EXIT 0
        subprocess.run([sys.executable, spec_mgr, "init-spec", "--workspace", ws43, "--part", "BracketMount"], check=True, capture_output=True, text=True)
        p_in_spec = subprocess.run([sys.executable, spec_mgr, "set-cr", "--workspace", ws43, "--id", "CR-001", "--status", "IN_SPEC"], capture_output=True, text=True)
        assert p_in_spec.returncode == 0
        p_chk_inspec = subprocess.run([sys.executable, spec_mgr, "check", "--workspace", ws43], capture_output=True, text=True)
        assert p_chk_inspec.returncode == 2 and "CR-001" in p_chk_inspec.stdout, f"T43d IN_SPEC must still veto: {p_chk_inspec.stdout}"
        subprocess.run([sys.executable, spec_mgr, "set-cr", "--workspace", ws43, "--id", "CR-001", "--status", "VERIFIED_3D", "--evidence", "step ok"], check=True, capture_output=True, text=True)
        subprocess.run([sys.executable, spec_mgr, "set-cr", "--workspace", ws43, "--id", "CR-002", "--status", "CLOSED", "--evidence", "protrusion 0.05 mm", "--rationale", "Zero aero drag on outer skin"], check=True, capture_output=True, text=True)
        cr_doc_d = json.load(open(os.path.join(ws43, "specs", "CHANGE_REQUESTS.json"), encoding="utf-8"))
        assert cr_doc_d["tickets"][0]["rationale"] == "Slope pushes cord out under clamp", f"T43d set-cr accidentally wiped CR-001 rationale: {cr_doc_d}"
        assert cr_doc_d["tickets"][1]["rationale"] == "Zero aero drag on outer skin", f"T43d set-cr failed to update CR-002 rationale: {cr_doc_d}"
        p_chk_ok = subprocess.run([sys.executable, spec_mgr, "check", "--workspace", ws43], capture_output=True, text=True)
        assert p_chk_ok.returncode == 0 and "PASS" in p_chk_ok.stdout, f"T43d check should pass once verified/closed: {p_chk_ok.returncode} {p_chk_ok.stdout}"

        # 43e. Real OCCT tests for audit_extraction_paths & audit_fastener_protrusion (dfa_fastener_access_auditor v1.6.0)
        occt_py = os.environ.get("CAD_OCCT_PYTHON", os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"))
        if os.path.isfile(occt_py):
            occt_snippet = "\n".join([
                "import json, os, sys",
                f"sys.path.insert(0, {scripts_dir!r})",
                "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox",
                "from OCP.gp import gp_Pnt",
                "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
                "import dfa_fastener_access_auditor as dfa",
                f"d = {ws43!r}",
                "def w(shape, name):",
                "    p = os.path.join(d, name)",
                "    wr = STEPControl_Writer()",
                "    wr.Transfer(shape, STEPControl_AsIs)",
                "    wr.Write(p)",
                "    return p",
                "part = BRepPrimAPI_MakeBox(gp_Pnt(0,0,0), gp_Pnt(6,6,6)).Solid()",
                "blocker = BRepPrimAPI_MakeBox(gp_Pnt(-2,-2,12), gp_Pnt(8,8,16)).Solid()",
                "side_wall = BRepPrimAPI_MakeBox(gp_Pnt(10,-2,0), gp_Pnt(14,8,20)).Solid()",
                "p_step = w(part, 'p43.step')",
                "b_step = w(blocker, 'b43.step')",
                "s_step = w(side_wall, 's43.step')",
                "skin = BRepPrimAPI_MakeBox(gp_Pnt(-10,-10,0), gp_Pnt(10,10,10)).Solid()",
                "bolt_ok = BRepPrimAPI_MakeBox(gp_Pnt(-1.5,-1.5,2), gp_Pnt(1.5,1.5,10.05)).Solid()",
                "bolt_bad = BRepPrimAPI_MakeBox(gp_Pnt(-1.5,-1.5,2), gp_Pnt(1.5,1.5,11.2)).Solid()",
                "sk_step = w(skin, 'skin43.step')",
                "bo_step = w(bolt_ok, 'bolt_ok.step')",
                "bb_step = w(bolt_bad, 'bolt_bad.step')",
                "ext_cfg = os.path.join(d, 'ext43.json')",
                "with open(ext_cfg, 'w') as f:",
                "    json.dump([",
                "        {'name':'ClearOut','part_step':p_step,'housing_step':s_step,'axis':[0,0,1],'distance_mm':20.0,'step_mm':4.0,'max_clash_mm3':0.05},",
                "        {'name':'BlockedOut','part_step':p_step,'housing_step':b_step,'axis':[0,0,1],'distance_mm':20.0,'step_mm':4.0,'max_clash_mm3':0.05},",
                "    ], f)",
                "er = dfa.audit_extraction_paths(ext_cfg)",
                "assert er['results'][0]['verdict'] == 'PASS' and er['results'][1]['verdict'] == 'VETO', er",
                "assert any('EXTRACTION_PATH_BLOCKED' in e for e in er['results'][1]['errors']), er",
                "fst_cfg = os.path.join(d, 'fst43.json')",
                "with open(fst_cfg, 'w') as f:",
                "    json.dump([",
                "        {'name':'BoltFlush','bolt_step':bo_step,'skin_step':sk_step,'outward_axis':[0,0,1],'max_protrusion_mm':0.15,'expected_head_side':'outer'},",
                "        {'name':'BoltOut','bolt_step':bb_step,'skin_step':sk_step,'outward_axis':[0,0,1],'max_protrusion_mm':0.15,'expected_head_side':'outer'},",
                "    ], f)",
                "fr = dfa.audit_fastener_protrusion(fst_cfg)",
                "assert fr['results'][0]['verdict'] == 'PASS' and fr['results'][1]['verdict'] == 'VETO', fr",
                "assert any('FASTENER_OUTSIDE_PROTRUSION' in e for e in fr['results'][1]['errors']), fr",
                "print('OCCT_T43_OK')",
            ])
            p_occt = subprocess.run([occt_py, "-c", occt_snippet], capture_output=True, text=True)
            assert p_occt.returncode == 0 and "OCCT_T43_OK" in p_occt.stdout, f"T43e OCCT checks failed: {p_occt.stdout} {p_occt.stderr}"

        # 43f. AGENTS.md strictly < 4096 bytes + zero project leaks in v5.0 touched files
        plugin_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        agents_sz = os.path.getsize(os.path.join(plugin_root, "rules", "AGENTS.md"))
        assert agents_sz < 4096, f"T43f rules/AGENTS.md too large: {agents_sz} >= 4096 bytes"
        leak_tokens = ("STRYX", "VTOL", "KST", "Aile_V10", "06_Aile", "05_Troncon", "08_Reservoir")
        for rel in (
            "rules/AGENTS.md",
            "scripts/cad_spec_manager.py",
            "scripts/dfa_fastener_access_auditor.py",
            "scripts/run_cad_gates.py",
            "scripts/cad_forensic_audit.py",
            "skills/cad-seal-gasket-design/SKILL.md",
            "skills/cad-mechanical-patterns/SKILL.md",
            "skills/cad-engineering-pipeline/SKILL.md",
            "agents/cad-architect-sketch.md",
            "agents/cad-architecture-change-gate.md",
            "agents/cad-master-orchestrator.md",
            "agents/cad-expert-fasteners-hardware.md",
            "agents/cad-expert-dfa-assembly-bom.md",
        ):
            txt = open(os.path.join(plugin_root, rel), encoding="utf-8").read()
            hits = [tok for tok in leak_tokens if tok in txt]
            assert not hits, f"T43f project leak {hits} in {rel}"
        print(f"[PASS] T43 v5.0 Spec Lock/CR Manager, CR Veto, OCCT Extraction/Protrusion & AGENTS.md ({agents_sz} B < 4096 B) OK")

        # 44. v5.0.2 Real OCCT Captive-Nut Audit (`FLOATING_OR_UNCAPTIVE_NUT_VETO`) & ORPHAN_PRINTED_STEP_NO_NATIVE_SC
        occt_py44 = None
        for cand_py in (
            os.environ.get("CAD_OCCT_PYTHON", ""),
            "/home/stargate/.cache/tracker-cad-venv/bin/python3",
            os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"),
        ):
            if cand_py and os.path.isfile(cand_py):
                occt_py44 = cand_py
                break
        assert occt_py44 is not None, "T44 requires an OCCT Python interpreter"

        ws44 = os.path.join(tmp, "proj_t44")
        os.makedirs(os.path.join(ws44, "specs"), exist_ok=True)
        occt_t44 = "\n".join([
            "import json, math, os, sys",
            f"sys.path.insert(0, {scripts_dir!r})",
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakePrism",
            "from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut",
            "from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "from OCP.gp import gp_Pnt, gp_Vec",
            "import dfa_fastener_access_auditor as dfa",
            f"d = {ws44!r}",
            "def wstep(sh, name):",
            "    p = os.path.join(d, name)",
            "    wr = STEPControl_Writer()",
            "    wr.Transfer(sh, STEPControl_AsIs)",
            "    wr.Write(p)",
            "    return p",
            "def make_hex(af, h, z0):",
            "    rc = (af / 2.0) / math.cos(math.radians(30.0))",
            "    poly = BRepBuilderAPI_MakePolygon()",
            "    for k in range(6):",
            "        a = math.radians(k * 60.0)",
            "        poly.Add(gp_Pnt(rc * math.cos(a), rc * math.sin(a), z0))",
            "    poly.Close()",
            "    f = BRepBuilderAPI_MakeFace(poly.Wire()).Face()",
            "    return BRepPrimAPI_MakePrism(f, gp_Vec(0, 0, h)).Shape()",
            "nut = make_hex(5.5, 4.0, 0.0)",
            "pocket = make_hex(5.75, 4.2, 0.0)",
            "block = BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, -4.0), gp_Pnt(10, 10, 4.0)).Shape()",
            "host_ok = BRepAlgoAPI_Cut(block, pocket).Shape()",
            "tube_raw = BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, 0.0), gp_Pnt(10, 10, 4.0)).Shape()",
            "host_nofloor = BRepAlgoAPI_Cut(tube_raw, make_hex(5.75, 6.0, -1.0)).Shape()",
            "nut_p = wstep(nut, 'nut44.step')",
            "host_ok_p = wstep(host_ok, 'host_ok44.step')",
            "host_nf_p = wstep(host_nofloor, 'host_nf44.step')",
            "specs = [",
            "    {'id':'FloatingNut','nut_step':nut_p,'host_step':host_ok_p,'axis':[0,0,1],'seat_dir':[0,0,-1],'nut_center':[40.0,40.0,2.0],'af_mm':5.5,'height_mm':4.0,'mode':'captive_pocket'},",
            "    {'id':'NoFloorNut','nut_step':nut_p,'host_step':host_nf_p,'axis':[0,0,1],'seat_dir':[0,0,-1],'af_mm':5.5,'height_mm':4.0,'mode':'captive_pocket'},",
            "    {'id':'SeatedCaptiveNut','nut_step':nut_p,'host_step':host_ok_p,'axis':[0,0,1],'seat_dir':[0,0,-1],'af_mm':5.5,'height_mm':4.0,'mode':'captive_pocket'},",
            "]",
            "rep = dfa.audit_captive_nuts(None, specs)",
            "r0, r1, r2 = rep['results']",
            "assert r0['verdict'] == 'VETO' and any('NO_BEARING_SEAT' in e for e in r0['errors']) and any('UNCAPTIVE_NO_ANTIROTATION_WALLS' in e for e in r0['errors']), r0",
            "assert r1['verdict'] == 'VETO' and any('NO_BEARING_SEAT' in e for e in r1['errors']) and r1['flats_supported'] >= 4, r1",
            "assert r2['verdict'] == 'PASS' and r2['seat_points_supported'] >= 4 and r2['flats_supported'] >= 4 and r2['clash_mm3'] <= 0.05, r2",
            "with open(os.path.join(d, 'specs', 'captive_nut_checks.json'), 'w') as f:",
            "    json.dump([specs[2]], f)",
            "print('OCCT_T44_OK')",
        ])
        p44 = subprocess.run([occt_py44, "-c", occt_t44], capture_output=True, text=True)
        assert p44.returncode == 0 and "OCCT_T44_OK" in p44.stdout, f"T44a OCCT captive-nut failed: {p44.stdout} {p44.stderr}"

        # Auto-detection of specs/captive_nut_checks.json via CLI
        dfa_sc = os.path.join(scripts_dir, "dfa_fastener_access_auditor.py")
        p44_cli = subprocess.run([occt_py44, dfa_sc, "--captive-nut-spec", os.path.join(ws44, "specs", "captive_nut_checks.json")], capture_output=True, text=True)
        assert p44_cli.returncode == 0 and "[PASS] [CAPTIVE-NUT] SeatedCaptiveNut" in p44_cli.stdout, f"T44b CLI failed: {p44_cli.stdout} {p44_cli.stderr}"

        # ORPHAN_PRINTED_STEP_NO_NATIVE_SC check (strict VETO vs retro-compatible WARN)
        ws44_n = os.path.join(tmp, "proj_t44_native")
        os.makedirs(ws44_n, exist_ok=True)
        with open(os.path.join(ws44_n, "LegacyPart.step"), "w", encoding="utf-8") as f:
            f.write("ISO-10303-21;")
        with open(os.path.join(ws44_n, "print_manufacturing_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": [{"part_id": "LegacyPart", "step_file": "LegacyPart.step", "process": "sla", "build_axis": "+Z"}]}, f)
        p44_warn = subprocess.run([sys.executable, forensic_sc, "--project", ws44_n], capture_output=True, text=True)
        assert p44_warn.returncode == 0 and "ORPHAN_PRINTED_STEP_NO_NATIVE_SC" in p44_warn.stdout, f"T44c retro-compat WARN failed: {p44_warn.returncode} {p44_warn.stdout}"
        p44_veto = subprocess.run([sys.executable, forensic_sc, "--project", ws44_n, "--strict-native"], capture_output=True, text=True)
        assert p44_veto.returncode == 2 and "ORPHAN_PRINTED_STEP_NO_NATIVE_SC" in p44_veto.stdout, f"T44d strict-native VETO failed: {p44_veto.returncode} {p44_veto.stdout}"
        print("[PASS] T44 v5.0.2 OCCT Captive-Nut Audit (FLOATING_OR_UNCAPTIVE_NUT_VETO) & ORPHAN_PRINTED_STEP_NO_NATIVE_SC OK")

        # 45. v5.0.2 Global Reusable Hardware Library (`cad_hardware_library.py`) — DIN985 (2 AP214 colors), DIN7991, idempotence, lookup & validate
        hw_lib_sc = os.path.join(scripts_dir, "cad_hardware_library.py")
        lib45 = os.path.join(tmp, "hw_lib_t45")
        p45_n = subprocess.run([occt_py44, hw_lib_sc, "generate", "--lib-dir", lib45, "--standard", "DIN985", "--thread", "M3", "--material", "A4", "--supplier", "CergyVis", "--json"], capture_output=True, text=True)
        assert p45_n.returncode == 0, f"T45a DIN985 generate failed: {p45_n.stdout} {p45_n.stderr}"
        gn = json.loads(p45_n.stdout)
        assert gn["status"] == "GENERATED" and os.path.isfile(gn["step_path"]), gn
        # Idempotence check
        p45_n2 = subprocess.run([occt_py44, hw_lib_sc, "generate", "--lib-dir", lib45, "--standard", "DIN985", "--thread", "M3", "--material", "A4", "--json"], capture_output=True, text=True)
        assert p45_n2.returncode == 0 and json.loads(p45_n2.stdout)["status"] == "REUSED", f"T45b idempotence failed: {p45_n2.stdout}"
        # DIN7991 M3x12
        p45_s = subprocess.run([occt_py44, hw_lib_sc, "generate", "--lib-dir", lib45, "--standard", "DIN7991", "--thread", "M3", "--length", "12", "--material", "A4", "--supplier", "CergyVis", "--json"], capture_output=True, text=True)
        assert p45_s.returncode == 0 and json.loads(p45_s.stdout)["status"] == "GENERATED", f"T45c DIN7991 failed: {p45_s.stdout} {p45_s.stderr}"
        # Lookup hit & miss (works with plain python3 too!)
        p45_lk_ok = subprocess.run([sys.executable, hw_lib_sc, "lookup", "--lib-dir", lib45, "--standard", "DIN985", "--thread", "M3"], capture_output=True, text=True)
        assert p45_lk_ok.returncode == 0 and p45_lk_ok.stdout.strip() == gn["step_path"], f"T45d lookup hit failed: {p45_lk_ok.stdout}"
        p45_lk_miss = subprocess.run([sys.executable, hw_lib_sc, "lookup", "--lib-dir", lib45, "--standard", "DIN985", "--thread", "M5"], capture_output=True, text=True)
        assert p45_lk_miss.returncode == 1, f"T45d lookup miss should exit 1: {p45_lk_miss.returncode}"
        # Validate
        p45_val = subprocess.run([occt_py44, hw_lib_sc, "validate", "--lib-dir", lib45, "--json"], capture_output=True, text=True)
        assert p45_val.returncode == 0 and json.loads(p45_val.stdout)["verdict"] == "PASS", f"T45e validate failed: {p45_val.stdout} {p45_val.stderr}"
        # Verify 2 distinct AP214 colors (stainless #cfd6de + PA66 blue #1e6bd6) via STEPCAFControl_Reader
        color_chk = "\n".join([
            "from OCP.TDocStd import TDocStd_Document",
            "from OCP.TCollection import TCollection_ExtendedString",
            "from OCP.XCAFDoc import XCAFDoc_DocumentTool",
            "from OCP.STEPCAFControl import STEPCAFControl_Reader",
            "from OCP.TDF import TDF_LabelSequence",
            "from OCP.Quantity import Quantity_Color",
            "import re",
            f"p = {gn['step_path']!r}",
            "txt = open(p).read()",
            "rgbs = re.findall(r\"COLOUR_RGB\\([^,]*,([0-9.eE+-]+),([0-9.eE+-]+),([0-9.eE+-]+)\\)\", txt)",
            "cols = {(round(float(r), 2), round(float(g), 2), round(float(b), 2)) for r, g, b in rgbs}",
            "assert len(cols) >= 2, f'expected >= 2 AP214 colors, got {cols}'",
            "has_inox = any(abs(r-0.81)<0.03 and abs(g-0.84)<0.03 and abs(b-0.87)<0.03 for r,g,b in cols)",
            "has_blue = any(abs(r-0.12)<0.03 and abs(g-0.42)<0.03 and abs(b-0.84)<0.03 for r,g,b in cols)",
            "assert has_inox and has_blue, f'missing inox or blue PA66 color: {cols}'",
            "doc = TDocStd_Document(TCollection_ExtendedString('MDTV-XCAF'))",
            "rd = STEPCAFControl_Reader()",
            "rd.SetColorMode(True)",
            "assert rd.ReadFile(p) == 1",
            "rd.Transfer(doc)",
            "ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())",
            "cl = TDF_LabelSequence()",
            "ct.GetColors(cl)",
            "assert cl.Length() >= 2, f'XCAF readback colors={cl.Length()}'",
            "print('COLORS_T45_OK', len(cols), cl.Length())",
        ])
        p45_col = subprocess.run([occt_py44, "-c", color_chk], capture_output=True, text=True)
        assert p45_col.returncode == 0 and "COLORS_T45_OK" in p45_col.stdout, f"T45f AP214 color check failed: {p45_col.stdout} {p45_col.stderr}"
        # Zero project leaks in v5.0.2 files + AGENTS.md < 4096 B
        v502_files = (
            "rules/AGENTS.md",
            "scripts/cad_hardware_library.py",
            "scripts/dfa_fastener_access_auditor.py",
            "scripts/run_cad_gates.py",
            "scripts/cad_forensic_audit.py",
            "agents/cad-expert-fasteners-hardware.md",
            "agents/cad-expert-dfa-assembly-bom.md",
            "agents/cad-master-orchestrator.md",
            "agents/cad-redteam-auditor.md",
            "agents/cad-workflow-retrospective.md",
            "skills/cad-cots-reconstruction/SKILL.md",
            "skills/cad-engineering-pipeline/SKILL.md",
        )
        for rel in v502_files:
            txt_v = open(os.path.join(plugin_root, rel), encoding="utf-8").read()
            hits_v = [tok for tok in leak_tokens if tok in txt_v]
            assert not hits_v, f"T45g project leak {hits_v} in {rel}"
        assert os.path.getsize(os.path.join(plugin_root, "rules", "AGENTS.md")) < 4096
        print("[PASS] T45 v5.0.2 Global Hardware Library (DIN985 2 AP214 colors, DIN7991, idempotence, lookup, validate) OK")

        # 46. v5.0.3 Subassembly-Scoped SolidCraft GUI Guard (`INCOMPLETE_SUBASSEMBLY_VETO`, pre_finish SHA-256 & intact global lock)
        ws46 = os.path.join(tmp, "proj_t46")
        os.makedirs(ws46, exist_ok=True)
        a1_step = os.path.join(ws46, "A1.step")
        a2_step = os.path.join(ws46, "A2.step")
        b1_step = os.path.join(ws46, "B1.step")
        with open(os.path.join(ws46, "print_manufacturing_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": [
                {"part_id": "A1", "step_file": "A1.step", "sc_file": "A1.sc", "subassembly": "sub_A", "coupled_parts": ["A2"], "process": "SLA", "build_axis": "+Z"},
                {"part_id": "A2", "step_file": "A2.step", "sc_file": "A2.sc", "subassembly": "sub_A", "coupled_parts": ["A1"], "process": "SLA", "build_axis": "+Z"},
                {"part_id": "B1", "step_file": "B1.step", "sc_file": "B1.sc", "subassembly": "sub_B", "process": "SLA", "build_axis": "+Z"},
            ]}, f)
        base46 = {**base, "conversationId": "conv-t46", "workspacePaths": [ws46], "cwd": ws46}
        run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46p", "name": "run_command", "args": {"CommandLine": "python3 build_ab.py"}}}, pdata)
        with open(a1_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* A1 V1 */")
        with open(a2_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* A2 V1 */")
        with open(b1_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* B1 V1 DIRTY */")
        run_hook({**base46, "hookEventName": "PostToolUse", "toolCall": {"id": "t46p", "name": "run_command", "args": {"CommandLine": "python3 build_ab.py"}}}, pdata)

        # Certify ONLY sub_A in pre_finish mode (NO Zebra, NO #17, NO #18, global parts={})
        with open(os.path.join(ws46, ".cad_gates_certified.json"), "w", encoding="utf-8") as f:
            json.dump({
                "runner": "run_cad_gates.py",
                "version": "2.8.0",
                "parts": {},
                "subassemblies": {
                    "sub_A": {
                        "passed": True,
                        "mode": "pre_finish",
                        "parts": {"A1.step": sha256_file(a1_step), "A2.step": sha256_file(a2_step)},
                        "coupled_complete": True,
                        "timestamp": "2026-12-31T22:00:00Z",
                    }
                },
            }, f)

        sc_full_a = os.path.join(ws46, "sub_A_review.sc")
        with zipfile.ZipFile(sc_full_a, "w") as zf:
            zf.writestr("document.json", json.dumps({"bodies": [{"name": "A1"}, {"name": "A2"}]}))
        with open(f"{sc_full_a}.subassembly.json", "w", encoding="utf-8") as f:
            json.dump({"subassembly": "sub_A", "project_dir": ws46, "included_parts": ["A1", "A2"]}, f)

        sc_inc_a = os.path.join(ws46, "sub_A_incomplete.sc")
        with zipfile.ZipFile(sc_inc_a, "w") as zf:
            zf.writestr("document.json", json.dumps({"bodies": [{"name": "A1"}]}))
        with open(f"{sc_inc_a}.subassembly.json", "w", encoding="utf-8") as f:
            json.dump({"subassembly": "sub_A", "project_dir": ws46, "included_parts": ["A1"]}, f)

        sc_auto_a = os.path.join(ws46, "sub_A_auto.sc")
        with zipfile.ZipFile(sc_auto_a, "w") as zf:
            zf.writestr("document.json", json.dumps({"bodies": [{"name": "A1"}, {"name": "A2"}]}))

        sc_spoof_a = os.path.join(ws46, "sub_A_spoof.sc")
        with zipfile.ZipFile(sc_spoof_a, "w") as zf:
            zf.writestr("document.json", json.dumps({"bodies": [{"name": "A1"}]}))
        with open(f"{sc_spoof_a}.subassembly.json", "w", encoding="utf-8") as f:
            json.dump({"subassembly": "sub_A", "project_dir": ws46, "included_parts": ["A1", "A2"]}, f)

        # T46a: complete sub_A (manifest) -> ALLOWED even while sub_B (B1) is uncertified & no #17/#18!
        out_46a, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46a", "name": "run_command", "args": {"CommandLine": f"solidcraft {sc_full_a}"}}}, pdata)
        assert out_46a.get("decision") == "allow", f"T46a blocked certified complete sub_A: {out_46a}"
        # T46b: incomplete sub_A (A1 alone without coupled A2) -> HARD DENY INCOMPLETE_SUBASSEMBLY_VETO!
        out_46b, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46b", "name": "run_command", "args": {"CommandLine": f"solidcraft {sc_inc_a}"}}}, pdata)
        assert out_46b.get("decision") == "deny" and "INCOMPLETE_SUBASSEMBLY_VETO" in out_46b.get("reason", "") and "A2" in out_46b.get("reason", "") and "B1" not in out_46b.get("reason", ""), f"T46b failed: {out_46b}"
        # T46c: complete sub_A auto-detected from .sc bodies (no manifest) -> ALLOWED!
        out_46c, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46c", "name": "run_command", "args": {"CommandLine": f"solidcraft {sc_auto_a}"}}}, pdata)
        assert out_46c.get("decision") == "allow", f"T46c failed auto-detected sub_A: {out_46c}"
        # T46d: bare A1.sc without manifest (coupled A2 missing) -> INCOMPLETE_SUBASSEMBLY_VETO!
        out_46d, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46d", "name": "run_command", "args": {"CommandLine": f"solidcraft {os.path.join(ws46, 'A1.sc')}"}}}, pdata)
        assert out_46d.get("decision") == "deny" and "INCOMPLETE_SUBASSEMBLY_VETO" in out_46d.get("reason", "") and "A2" in out_46d.get("reason", ""), f"T46d failed: {out_46d}"
        # T46e: spoofed manifest claiming A2 when .sc only holds A1 -> INCOMPLETE_SUBASSEMBLY_VETO!
        out_46e, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46e", "name": "run_command", "args": {"CommandLine": f"solidcraft {sc_spoof_a}"}}}, pdata)
        assert out_46e.get("decision") == "deny" and "INCOMPLETE_SUBASSEMBLY_VETO" in out_46e.get("reason", ""), f"T46e allowed spoofed manifest: {out_46e}"
        # T46f: 1-byte edit to A1.step invalidates sub_A SHA-256 -> DENIED with exact sub_A command (no mention of B1)
        with open(a1_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* A1 V2 */")
        out_46f, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46f", "name": "run_command", "args": {"CommandLine": f"solidcraft {sc_full_a}"}}}, pdata)
        assert out_46f.get("decision") == "deny" and "A1.step" in out_46f.get("reason", "") and "--subassembly sub_A --pre-finish" in out_46f.get("reason", "") and "B1.step" not in out_46f.get("reason", ""), f"T46f failed: {out_46f}"
        # T46g: restore A1.step -> Full_Assembly.sc MUST STAY DENIED while B1 is uncertified!
        with open(a1_step, "w", encoding="utf-8") as f:
            f.write("ISO-10303-21; /* A1 V1 */")
        out_46g, _ = run_hook({**base46, "hookEventName": "PreToolUse", "toolCall": {"id": "t46g", "name": "run_command", "args": {"CommandLine": f"solidcraft {os.path.join(ws46, 'Full_Assembly.sc')}"}}}, pdata)
        assert out_46g.get("decision") == "deny" and "B1.step" in out_46g.get("reason", ""), f"T46g leaked Full_Assembly.sc: {out_46g}"
        print("[PASS] T46 v5.0.3 Subassembly-Scoped GUI Guard OK (complete sub_A allowed, incomplete/spoofed/stale vetoed, Full_Assembly stays locked)")

        # 47. v5.0.3 CLI `run_cad_gates.py --subassembly sub_A --pre-finish` (scoped CR + coupled check + non-corrupting cert receipt)
        ws47 = os.path.join(tmp, "proj_t47")
        os.makedirs(os.path.join(ws47, "specs"), exist_ok=True)
        occt_t47 = "\n".join([
            "import os",
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "from OCP.gp import gp_Pnt",
            f"d = {ws47!r}",
            "for nm, dx, dy, dz in (('A1.step', 20, 20, 10), ('A2.step', 16, 16, 8), ('B1.step', 12, 12, 6)):",
            "    wr = STEPControl_Writer()",
            "    wr.Transfer(BRepPrimAPI_MakeBox(gp_Pnt(0,0,0), gp_Pnt(dx,dy,dz)).Solid(), STEPControl_AsIs)",
            "    wr.Write(os.path.join(d, nm))",
            "print('OCCT_T47_OK')",
        ])
        p47_gen = subprocess.run([occt_py44, "-c", occt_t47], capture_output=True, text=True)
        assert p47_gen.returncode == 0 and "OCCT_T47_OK" in p47_gen.stdout, f"T47 STEP gen failed: {p47_gen.stdout} {p47_gen.stderr}"
        clean_sc_doc = {"features": [{"id": 1, "name": "MS1_Clean", "type": "sketch", "suppressed": False, "sketch": {"points": [{"fixed": True}, {"fixed": False}], "curves": [{"type": "line"}], "constraints": [{"type": "horizontal"}, {"type": "distance_x"}]}}]}
        for nm in ("A1.sc", "A2.sc", "B1.sc"):
            with zipfile.ZipFile(os.path.join(ws47, nm), "w") as zf:
                zf.writestr("document.json", json.dumps(clean_sc_doc))
        with open(os.path.join(ws47, "print_manufacturing_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"parts": [
                {"part_id": "A1", "step_file": "A1.step", "sc_file": "A1.sc", "subassembly": "sub_A", "coupled_parts": ["A2"], "process": "SLA", "build_axis": "+Z", "supports_policy": "ZERO_SUPPORT"},
                {"part_id": "A2", "step_file": "A2.step", "sc_file": "A2.sc", "subassembly": "sub_A", "coupled_parts": ["A1"], "process": "SLA", "build_axis": "+Z", "supports_policy": "ZERO_SUPPORT"},
                {"part_id": "B1", "step_file": "B1.step", "sc_file": "B1.sc", "subassembly": "sub_B", "process": "SLA", "build_axis": "+Z", "supports_policy": "ZERO_SUPPORT"},
            ]}, f)
        # CR-001 OPEN on independent B1 (no SPEC_B1.md!), CR-002 VERIFIED_3D on A1 (with SPEC_A1.md)
        subprocess.run([sys.executable, spec_mgr, "init-spec", "--workspace", ws47, "--part", "A1"], check=True, capture_output=True, text=True)
        subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws47, "--part", "B1", "--title", "Unfinished sub_B tweak", "--impact", "TARGETED", "--test", "check B1"], check=True, capture_output=True, text=True)
        subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws47, "--part", "A1", "--title", "Verified A1 feature", "--impact", "TARGETED", "--test", "check A1"], check=True, capture_output=True, text=True)
        subprocess.run([sys.executable, spec_mgr, "set-cr", "--workspace", ws47, "--id", "CR-002", "--status", "VERIFIED_3D", "--evidence", "A1 ok"], check=True, capture_output=True, text=True)

        env47 = dict(os.environ)
        env47["CAD_OCCT_PYTHON"] = occt_py44
        p47_ok = subprocess.run([sys.executable, gates_sc, "--project", ws47, "--subassembly", "sub_A", "--pre-finish", "--skip-cots"], env=env47, capture_output=True, text=True)
        assert p47_ok.returncode == 0, f"T47a --subassembly sub_A --pre-finish failed: {p47_ok.stdout}\n{p47_ok.stderr}"
        cert47 = json.load(open(os.path.join(ws47, ".cad_gates_certified.json"), encoding="utf-8"))
        assert cert47.get("parts") == {}, f"T47b global parts must stay untouched: {cert47}"
        sub47 = (cert47.get("subassemblies") or {}).get("sub_A")
        assert sub47 and sub47["passed"] is True and sub47["mode"] == "pre_finish" and sub47["coupled_complete"] is True, f"T47c bad subassemblies receipt: {cert47}"
        assert sub47["parts"]["A1.step"] == sha256_file(os.path.join(ws47, "A1.step")) and sub47["parts"]["A2.step"] == sha256_file(os.path.join(ws47, "A2.step")), f"T47d SHA mismatch: {sub47}"
        assert "B1.step" not in sub47["parts"], f"T47d leaked B1 into sub_A receipt: {sub47}"

        # Add OPEN CR on A1 -> MUST veto sub_A with EXIT 2!
        subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws47, "--part", "A1", "--title", "Open A1 blocker", "--impact", "TARGETED", "--test", "recheck A1"], check=True, capture_output=True, text=True)
        p47_cr = subprocess.run([sys.executable, gates_sc, "--project", ws47, "--subassembly", "sub_A", "--pre-finish", "--skip-cots"], env=env47, capture_output=True, text=True)
        assert p47_cr.returncode == 2 and "OPEN_CHANGE_REQUESTS_VETO" in p47_cr.stdout and "CR-003" in p47_cr.stdout, f"T47e failed to veto open CR on sub_A: {p47_cr.returncode} {p47_cr.stdout}"
        subprocess.run([sys.executable, spec_mgr, "set-cr", "--workspace", ws47, "--id", "CR-003", "--status", "CLOSED", "--evidence", "done"], check=True, capture_output=True, text=True)

        # Missing coupled part A2.step on disk -> EXIT 2!
        a2_backup = open(os.path.join(ws47, "A2.step"), "rb").read()
        os.remove(os.path.join(ws47, "A2.step"))
        p47_miss = subprocess.run([sys.executable, gates_sc, "--project", ws47, "--subassembly", "sub_A", "--pre-finish", "--skip-cots"], env=env47, capture_output=True, text=True)
        assert p47_miss.returncode == 2 and "INCOMPLETE_SUBASSEMBLY_STEP_MISSING" in p47_miss.stdout, f"T47f failed to veto missing coupled A2.step: {p47_miss.returncode} {p47_miss.stdout}"
        with open(os.path.join(ws47, "A2.step"), "wb") as f:
            f.write(a2_backup)

        # Unknown subassembly -> EXIT 2!
        p47_unk = subprocess.run([sys.executable, gates_sc, "--project", ws47, "--subassembly", "unknown_grp", "--pre-finish", "--skip-cots"], env=env47, capture_output=True, text=True)
        assert p47_unk.returncode == 2 and "SUBASSEMBLY_UNKNOWN_OR_EMPTY" in p47_unk.stdout, f"T47g failed to veto unknown subassembly: {p47_unk.returncode} {p47_unk.stdout}"

        # Verify AGENTS.md < 4096 B & zero project leaks across v5.0.3 modified files
        agents_sz_47 = os.path.getsize(os.path.join(plugin_root, "rules", "AGENTS.md"))
        assert agents_sz_47 < 4096, f"T47h rules/AGENTS.md >= 4096 bytes: {agents_sz_47}"
        v503_files = (
            "rules/AGENTS.md",
            "hooks/cad_workflow_guard.py",
            "scripts/run_cad_gates.py",
            "scripts/cad_spec_manager.py",
            "agents/cad-master-orchestrator.md",
            "skills/cad-engineering-pipeline/SKILL.md",
        )
        for rel in v503_files:
            txt_v = open(os.path.join(plugin_root, rel), encoding="utf-8").read()
            hits_v = [tok for tok in leak_tokens if tok in txt_v]
            assert not hits_v, f"T47h project leak {hits_v} in {rel}"
        print(f"[PASS] T47 v5.0.3 CLI run_cad_gates --subassembly --pre-finish OK (scoped CR, coupled veto, non-corrupting cert, AGENTS.md={agents_sz_47} B)")

        # 48. v5.0.4 DFM `supported_island_zones` (strictly bounded, CR-traceable, anti-cheat)
        dfm_sc = os.path.join(scripts_dir, "dfm_geometry_auditor.py")
        ws48 = os.path.join(tmp, "proj_t48")
        sub48 = os.path.join(ws48, "build", "parts")
        os.makedirs(sub48, exist_ok=True)
        os.makedirs(os.path.join(ws48, "specs"), exist_ok=True)
        lug_step = os.path.join(sub48, "BracketLug.step")
        # Single solid inverted-L bracket with a hanging tab (12 x 7 = 84 mm² floating flat bottom @ Z=12, center [24, 3.5, 12])
        occt_t48 = "\n".join([
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox",
            "from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "from OCP.gp import gp_Pnt",
            "b1 = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(12, 12, 4)).Shape()",
            "b2 = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 4), gp_Pnt(6, 12, 30)).Shape()",
            "b3 = BRepPrimAPI_MakeBox(gp_Pnt(6, 0, 24), gp_Pnt(30, 7, 30)).Shape()",
            "b4 = BRepPrimAPI_MakeBox(gp_Pnt(18, 0, 12), gp_Pnt(30, 7, 24)).Shape()",
            "s = BRepAlgoAPI_Fuse(b1, b2).Shape()",
            "s = BRepAlgoAPI_Fuse(s, b3).Shape()",
            "s = BRepAlgoAPI_Fuse(s, b4).Shape()",
            "wr = STEPControl_Writer()",
            "wr.Transfer(s, STEPControl_AsIs)",
            f"wr.Write({lug_step!r})",
            "print('OCCT_T48_OK')",
        ])
        p48_gen = subprocess.run([occt_py44, "-c", occt_t48], capture_output=True, text=True)
        assert p48_gen.returncode == 0 and "OCCT_T48_OK" in p48_gen.stdout, f"T48 STEP gen failed: {p48_gen.stdout} {p48_gen.stderr}"

        subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws48, "--part", "BracketLug", "--title", "Vertical support under hanging lug", "--impact", "TARGETED", "--test", "check lug support"], check=True, capture_output=True, text=True)

        def _run_dfm48(entry_dict, tag, extra_args=None):
            plan_p = os.path.join(sub48, f"plan_{tag}.json")
            out_p = os.path.join(sub48, f"out_{tag}.json")
            with open(plan_p, "w", encoding="utf-8") as fp:
                json.dump({"parts": [entry_dict]}, fp)
            cmd = [occt_py44, dfm_sc, lug_step, "--plan", plan_p, "--json", out_p] + (extra_args or [])
            pr = subprocess.run(cmd, capture_output=True, text=True)
            rpt = json.load(open(out_p, encoding="utf-8")) if os.path.isfile(out_p) else {}
            return pr, rpt

        base_entry48 = {
            "part_id": "BracketLug",
            "step_file": "BracketLug.step",
            "process": "sla",
            "build_axis": "+Z",
            "supports_policy": "SUPPORTS_ALLOWED",
            "human_approved_waiver": True,
        }

        # T48a: baseline WITHOUT supported_island_zones -> HARD VETO (84 mm² > 20 mm²)
        pr48a, r48a = _run_dfm48(base_entry48, "base")
        assert pr48a.returncode == 2 and r48a.get("verdict") == "VETO", f"T48a baseline should VETO: {pr48a.returncode} {r48a.get('veto_reasons')}"
        assert any(fs["area_mm2"] >= 80.0 and fs["severity"] == "VETO" for fs in r48a.get("floating_midair_starts", [])), f"T48a missing floating start VETO: {r48a.get('floating_midair_starts')}"

        # T48a2: CR-001 exists WITHOUT human_approved_waiver -> HARD VETO (v2.3.2 anti-cheat)
        pr48_unapp_cr, r48_unapp_cr = _run_dfm48({**base_entry48, "supported_island_zones": [{
            "name": "lug_tab_support",
            "cr_id": "CR-001",
            "human_approved": True,
            "rationale": "Explicit vertical support under hanging lug",
            "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5],
            "max_area_mm2": 120.0,
            "tolerance_mm": 0.5,
        }]}, "unapp_cr_ticket")
        assert pr48_unapp_cr.returncode == 2 and r48_unapp_cr.get("verdict") == "VETO", f"T48a2 unapproved CR bypassed VETO: {pr48_unapp_cr.returncode} {r48_unapp_cr.get('waived_supported_islands')}"
        assert any("cr_missing_human_approved_waiver" in str(rj.get("reason", "")) for rj in r48_unapp_cr.get("rejected_supported_island_zones", [])), f"T48a2 missing reason: {r48_unapp_cr.get('rejected_supported_island_zones')}"

        # Approve human_approved_waiver on CR-001 for positive T48b/T48c cases
        cr48_path = os.path.join(ws48, "specs", "CHANGE_REQUESTS.json")
        cr48_doc = json.load(open(cr48_path, encoding="utf-8"))
        cr48_doc["tickets"][0]["human_approved_waiver"] = True
        with open(cr48_path, "w", encoding="utf-8") as fp:
            json.dump(cr48_doc, fp, indent=2)

        # T48b: valid bbox_mm + cr_id in parent specs/CHANGE_REQUESTS.json -> PASS with waived_supported_islands recorded
        pr48b, r48b = _run_dfm48({**base_entry48, "supported_island_zones": [{
            "name": "lug_tab_support",
            "cr_id": "CR-001",
            "human_approved": True,
            "rationale": "Explicit vertical support under hanging lug",
            "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5],
            "max_area_mm2": 120.0,
            "tolerance_mm": 0.5,
        }]}, "valid_bbox")
        assert pr48b.returncode == 0 and r48b.get("verdict") == "PASS", f"T48b valid zone failed: {pr48b.returncode} {r48b.get('veto_reasons')} {pr48b.get('rejected_supported_island_zones')}"
        assert len(r48b.get("waived_supported_islands", [])) >= 1, f"T48b missing waived_supported_islands: {r48b}"
        assert all(w["cr_id"] == "CR-001" and w["zone"] == "lug_tab_support" and w["cr_verified_in_specs"] is True for w in r48b["waived_supported_islands"]), f"T48b bad waived record: {r48b['waived_supported_islands']}"
        assert r48b.get("tool", "").endswith("v2.3.2"), f"T48b bad version string: {r48b.get('tool')}"

        # T48c: valid axis_range_mm + xy_bbox_mm AND center_mm + radius_mm -> PASS
        pr48c, r48c = _run_dfm48({**base_entry48, "supported_island_zones": [{
            "name": "lug_axis_xy",
            "cr_id": "CR-001",
            "human_approved": True,
            "axis_range_mm": [11.0, 13.5],
            "xy_bbox_mm": [17.0, -1.0, 31.0, 8.0],
            "center_mm": [24.0, 3.5, 12.2],
            "radius_mm": 3.0,
            "max_area_mm2": 120.0,
        }]}, "valid_axis")
        assert pr48c.returncode == 0 and r48c.get("verdict") == "PASS" and r48c.get("waived_supported_islands"), f"T48c axis/center zone failed: {pr48c.returncode} {r48c.get('veto_reasons')}"

        # T48d: anti-cheat negatives — EVERY one MUST HARD VETO (EXIT 2)!
        neg_cases = [
            ("out_of_bbox", {**base_entry48, "supported_island_zones": [{"name": "wrong_pos", "cr_id": "CR-001", "human_approved": True, "bbox_mm": [0.0, 0.0, 11.0, 5.0, 5.0, 13.5], "max_area_mm2": 120.0}]}),
            ("area_too_small", {**base_entry48, "supported_island_zones": [{"name": "tiny_cap", "cr_id": "CR-001", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 50.0}]}),
            ("area_over_300", {**base_entry48, "supported_island_zones": [{"name": "huge_cap", "cr_id": "CR-001", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 350.0}]}),
            ("fake_cr_id", {**base_entry48, "supported_island_zones": [{"name": "fake_cr", "cr_id": "CR-999", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0}]}),
            ("missing_cr_id", {**base_entry48, "supported_island_zones": [{"name": "no_cr", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0}]}),
            ("zone_not_approved", {**base_entry48, "supported_island_zones": [{"name": "unapp", "cr_id": "CR-001", "human_approved": False, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0}]}),
            ("plan_no_waiver", {**base_entry48, "human_approved_waiver": False, "supported_island_zones": [{"name": "no_waiver", "cr_id": "CR-001", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0}]}),
            ("wrong_policy", {**base_entry48, "supports_policy": "MINIMAL_INTERNAL_SUPPORTS", "supported_island_zones": [{"name": "wrong_pol", "cr_id": "CR-001", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0}]}),
            ("tol_over_2mm", {**base_entry48, "supported_island_zones": [{"name": "wide_tol", "cr_id": "CR-001", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0, "tolerance_mm": 2.5}]}),
        ]
        for tag, ent in neg_cases:
            pr_n, r_n = _run_dfm48(ent, f"neg_{tag}")
            assert pr_n.returncode == 2 and r_n.get("verdict") == "VETO", f"T48d negative '{tag}' bypassed VETO: rc={pr_n.returncode} waived={r_n.get('waived_supported_islands')} rej={r_n.get('rejected_supported_island_zones')}"

        # T48e: isolated workspace without specs/CHANGE_REQUESTS.json -> requires non-empty rationale; explicit --specs-dir missing fails closed
        iso48 = os.path.join(tmp, "proj_t48_nospecs")
        os.makedirs(iso48, exist_ok=True)
        iso_step = os.path.join(iso48, "BracketLug.step")
        with open(lug_step, "rb") as src_f, open(iso_step, "wb") as dst_f:
            dst_f.write(src_f.read())
        def _run_iso48(zone_dict, tag, extra_args=None):
            plan_p = os.path.join(iso48, f"plan_{tag}.json")
            out_p = os.path.join(iso48, f"out_{tag}.json")
            with open(plan_p, "w", encoding="utf-8") as fp:
                json.dump({"parts": [{**base_entry48, "supported_island_zones": [zone_dict]}]}, fp)
            cmd = [occt_py44, dfm_sc, iso_step, "--plan", plan_p, "--json", out_p] + (extra_args or [])
            pr = subprocess.run(cmd, capture_output=True, text=True)
            rpt = json.load(open(out_p, encoding="utf-8")) if os.path.isfile(out_p) else {}
            return pr, rpt
        z_iso_base = {"name": "iso_lug", "cr_id": "CR-042", "human_approved": True, "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5], "max_area_mm2": 120.0}
        pr_iso_no_rat, r_iso_no_rat = _run_iso48(z_iso_base, "no_rat")
        assert pr_iso_no_rat.returncode == 2 and r_iso_no_rat.get("verdict") == "VETO", f"T48e no-specs without rationale bypassed VETO: {r_iso_no_rat.get('rejected_supported_island_zones')}"
        pr_iso_rat, r_iso_rat = _run_iso48({**z_iso_base, "rationale": "Isolated bench test vertical lug support"}, "with_rat")
        assert pr_iso_rat.returncode == 0 and r_iso_rat.get("verdict") == "PASS" and all(w["cr_verified_in_specs"] is False and w["cr_source"] == "ISOLATED_NO_SPECS_FILE" for w in r_iso_rat.get("waived_supported_islands", [])), f"T48e no-specs with rationale failed: {r_iso_rat.get('veto_reasons')} {r_iso_rat.get('rejected_supported_island_zones')}"
        assert r_iso_rat.get("supported_island_cr_source") == "ISOLATED_NO_SPECS_FILE", f"T48e bad cr_source: {r_iso_rat.get('supported_island_cr_source')}"
        pr_iso_miss_specs, r_iso_miss_specs = _run_iso48({**z_iso_base, "rationale": "Must fail closed"}, "miss_specs_dir", extra_args=["--specs-dir", os.path.join(iso48, "nonexistent_specs")])
        assert pr_iso_miss_specs.returncode == 2 and r_iso_miss_specs.get("verdict") == "VETO", f"T48e explicit missing --specs-dir bypassed VETO: {r_iso_miss_specs}"

        # T48f: zero project leaks in v5.0.4 modified script
        txt_dfm48 = open(os.path.join(plugin_root, "scripts", "dfm_geometry_auditor.py"), encoding="utf-8").read()
        hits_dfm48 = [tok for tok in leak_tokens if tok in txt_dfm48]
        assert not hits_dfm48, f"T48f project leak {hits_dfm48} in scripts/dfm_geometry_auditor.py"
        print("[PASS] T48 v5.0.4 DFM supported_island_zones OK (bbox/axis/center PASS, out-of-bbox/area/cap/fake-CR/no-waiver/wrong-policy/tol>2mm/no-rationale VETO)")

        # 49. v5.0.5 Functional OCCT `clamp_contact` + `run_cad_gates.py` auto-detect + `cad_forensic_audit.py` v4.5.0 anti-legacy copy-paste
        dfa_sc49 = os.path.join(scripts_dir, "dfa_fastener_access_auditor.py")
        gates_sc49 = os.path.join(scripts_dir, "run_cad_gates.py")
        forensic_sc49 = os.path.join(scripts_dir, "cad_forensic_audit.py")
        ws49 = os.path.join(tmp, "proj_t49")
        os.makedirs(os.path.join(ws49, "specs"), exist_ok=True)
        occt_t49 = "\n".join([
            "import math, os",
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeCone",
            "from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut",
            "from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir, gp_Trsf, gp_Vec",
            f"out = {ws49!r}",
            "def write_step(sh, fn):",
            "    wr = STEPControl_Writer()",
            "    wr.Transfer(sh, STEPControl_AsIs)",
            "    wr.Write(os.path.join(out, fn))",
            "ax_host = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(0, 1, 0))",
            "host_open = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(ax_host, 15.0, 30.0, math.pi).Shape(), BRepPrimAPI_MakeCylinder(ax_host, 10.1, 32.0, math.pi).Shape()).Shape()",
            "write_step(host_open, 'host_open.step')",
            "ax_z = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))",
            "host_closed = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(ax_z, 15.0, 30.0).Shape(), BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -1), gp_Dir(0, 0, 1)), 10.1, 32.0).Shape()).Shape()",
            "write_step(host_closed, 'host_closed_ring.step')",
            "a0 = -math.radians(70.0)",
            "ax_clamp = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(math.cos(a0), math.sin(a0), 0.0))",
            "clamp_good = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(ax_clamp, 14.0, 30.0, math.radians(140.0)).Shape(), BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -1), gp_Dir(0, 0, 1), gp_Dir(math.cos(a0), math.sin(a0), 0.0)), 10.05, 32.0, math.radians(140.0)).Shape()).Shape()",
            "write_step(clamp_good, 'clamp_good.step')",
            "tr = gp_Trsf(); tr.SetTranslation(gp_Vec(2.0, 0.0, 0.0))",
            "clamp_float = BRepBuilderAPI_Transform(clamp_good, tr, True).Shape()",
            "write_step(clamp_float, 'clamp_floating.step')",
            "ax_b_outer = gp_Ax2(gp_Pnt(0, 0, -10.0), gp_Dir(0, 0, 1))",
            "b_outer = BRepPrimAPI_MakeCylinder(ax_b_outer, 14.5, 20.0).Shape()",
            "b_straight_bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -11.0), gp_Dir(0, 0, 1)), 10.1, 22.0).Shape()",
            "b_straight = BRepAlgoAPI_Cut(b_outer, b_straight_bore).Shape()",
            "write_step(b_straight, 'bushing_straight.step')",
            "cone_top = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 2.0), gp_Dir(0, 0, 1)), 10.1, 10.95, 8.5).Shape()",
            "cone_bot = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, -2.0), gp_Dir(0, 0, -1)), 10.1, 10.95, 8.5).Shape()",
            "b_hg = BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(b_straight, cone_top).Shape(), cone_bot).Shape()",
            "write_step(b_hg, 'bushing_hourglass_ok.step')",
            "b_thin = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(ax_b_outer, 11.2, 20.0).Shape(), b_straight_bore).Shape()",
            "write_step(b_thin, 'bushing_paper_thin.step')",
            "print('OCCT_T49_T50_OK')",
        ])
        p49_gen = subprocess.run([occt_py44, "-c", occt_t49], capture_output=True, text=True)
        assert p49_gen.returncode == 0 and "OCCT_T49_T50_OK" in p49_gen.stdout, f"T49/T50 STEP gen failed: {p49_gen.stdout} {p49_gen.stderr}"

        def _run_func49(checks_list, tag):
            sp = os.path.join(ws49, "specs", f"func_{tag}.json")
            outp = os.path.join(ws49, f"func_out_{tag}.json")
            with open(sp, "w", encoding="utf-8") as fp:
                json.dump({"checks": checks_list}, fp)
            pr = subprocess.run([occt_py44, dfa_sc49, "--functional-spec", sp, "--json", outp], capture_output=True, text=True)
            rpt = json.load(open(outp, encoding="utf-8")) if os.path.isfile(outp) else {}
            return pr, rpt

        base_clamp = {
            "type": "clamp_contact",
            "name": "tube_sandwich_clamp",
            "clamp_step": "clamp_good.step",
            "host_step": "host_open.step",
            "clamp_dir": [1.0, 0.0, 0.0],
            "max_contact_gap_mm": 0.25,
            "min_clamp_arc_deg": 75.0,
            "min_host_open_arc_deg": 90.0,
            "targets": [{"name": "tube_1", "center": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0], "radius_mm": 10.0, "span_min_mm": 0.0, "span_max_mm": 30.0}],
        }
        p49_ok, r49_ok = _run_func49([base_clamp], "clamp_ok")
        assert p49_ok.returncode == 0 and r49_ok.get("verdict") == "PASS" and r49_ok.get("version") == "1.8.1", f"T49a valid clamp failed: {p49_ok.returncode} {p49_ok.stdout} {p49_ok.stderr}"
        t49_m = r49_ok["functional_contracts"][0]["targets"][0]
        assert t49_m["clamp_arc_deg"] >= 75.0 and t49_m["host_open_arc_deg"] >= 90.0, f"T49a unexpected metrics: {t49_m}"

        p49_flt, r49_flt = _run_func49([{**base_clamp, "clamp_step": "clamp_floating.step"}], "clamp_float")
        assert p49_flt.returncode == 2 and "USELESS_CLAMP_NO_CONTACT" in json.dumps(r49_flt), f"T49b floating clamp not vetoed: {p49_flt.returncode} {r49_flt}"

        p49_ring, r49_ring = _run_func49([{**base_clamp, "host_step": "host_closed_ring.step"}], "clamp_ring")
        assert p49_ring.returncode == 2 and "CLOSED_RING_BLOCKS_CLAMP" in json.dumps(r49_ring), f"T49c closed ring not vetoed: {p49_ring.returncode} {r49_ring}"

        # T49d: auto-detection of specs/functional_checks.json via run_cad_gates.py v2.9.0
        auto_fc = os.path.join(ws49, "specs", "functional_checks.json")
        with open(auto_fc, "w", encoding="utf-8") as fp:
            json.dump({"checks": [{**base_clamp, "clamp_step": "clamp_floating.step"}]}, fp)
        with open(os.path.join(ws49, "print_manufacturing_plan.json"), "w", encoding="utf-8") as fp:
            json.dump({"parts": []}, fp)
        p49_g = subprocess.run([sys.executable, gates_sc49, "--project", ws49, "--skip-cots"], capture_output=True, text=True)
        assert p49_g.returncode == 2 and "USELESS_CLAMP_NO_CONTACT" in p49_g.stdout, f"T49d run_cad_gates did not auto-detect functional_checks.json VETO: {p49_g.returncode} {p49_g.stdout}"
        with open(auto_fc, "w", encoding="utf-8") as fp:
            json.dump({"checks": [base_clamp]}, fp)
        p49_g_ok = subprocess.run([sys.executable, gates_sc49, "--project", ws49, "--skip-cots"], capture_output=True, text=True)
        assert p49_g_ok.returncode == 0 and "functional=True" in p49_g_ok.stdout, f"T49d run_cad_gates valid auto-detect failed: {p49_g_ok.returncode} {p49_g_ok.stdout}"

        # T49e: cad_forensic_audit.py v4.5.0 LEGACY_COPY_PASTE_SUSPECT warning (no false positives in tests/docs)
        with open(os.path.join(ws49, "build_part.py"), "w", encoding="utf-8") as fp:
            fp.write("# EXACT V3 bushing block\n# copied from legacy script\n# reused old v2 spline\n")
        os.makedirs(os.path.join(ws49, "tests"), exist_ok=True)
        os.makedirs(os.path.join(ws49, "docs"), exist_ok=True)
        with open(os.path.join(ws49, "tests", "test_build.py"), "w", encoding="utf-8") as fp:
            fp.write("# EXACT V9 test fixture\n")
        with open(os.path.join(ws49, "docs", "notes.py"), "w", encoding="utf-8") as fp:
            fp.write("# copied from legacy example\n")
        p49_for = subprocess.run([sys.executable, forensic_sc49, "--project", ws49], capture_output=True, text=True)
        r49_for = json.loads(p49_for.stdout)
        assert p49_for.returncode == 0 and r49_for.get("tool", "").endswith("v4.5.0"), f"T49e forensic bad rc/ver: {p49_for.returncode} {r49_for.get('tool')}"
        leg_hits = r49_for.get("legacy_copy_paste_suspects", [])
        assert len(leg_hits) == 3 and all(h["file"] == "build_part.py" for h in leg_hits), f"T49e unexpected legacy hits: {leg_hits}"
        assert any("LEGACY_COPY_PASTE_SUSPECT" in w for w in r49_for.get("warnings", [])), f"T49e missing warning: {r49_for.get('warnings')}"

        # T49f: AGENTS.md < 4096 B & zero project leaks across v5.0.5 modified files
        agents_sz_49 = os.path.getsize(os.path.join(plugin_root, "rules", "AGENTS.md"))
        assert agents_sz_49 < 4096, f"T49f rules/AGENTS.md >= 4096 B: {agents_sz_49}"
        v505_files = (
            "rules/AGENTS.md",
            "scripts/dfa_fastener_access_auditor.py",
            "scripts/run_cad_gates.py",
            "scripts/cad_forensic_audit.py",
            "agents/cad-architect-sketch.md",
            "agents/cad-builder-mechanical.md",
            "agents/cad-expert-dfa-assembly-bom.md",
            "agents/cad-redteam-auditor.md",
            "agents/cad-master-orchestrator.md",
            "skills/cad-engineering-pipeline/SKILL.md",
        )
        for rel in v505_files:
            txt_v = open(os.path.join(plugin_root, rel), encoding="utf-8").read()
            hits_v = [tok for tok in leak_tokens if tok in txt_v]
            assert not hits_v, f"T49f project leak {hits_v} in {rel}"
        print(f"[PASS] T49 v5.0.5 Functional clamp_contact + run_cad_gates auto-detect + forensic LEGACY_COPY_PASTE_SUSPECT OK (AGENTS.md={agents_sz_49} B)")

        # 50. v5.0.5 Functional OCCT `bushing_guide` (hourglass PASS, paper-thin wall VETO, missing hourglass taper VETO + direct API)
        base_bushing = {
            "type": "bushing_guide",
            "name": "guide_sleeve",
            "part_step": "bushing_hourglass_ok.step",
            "center": [0.0, 0.0, 0.0],
            "axis": [0.0, 0.0, 1.0],
            "tube_radius_mm": 10.0,
            "length_mm": 20.0,
            "min_wall_mm": 2.5,
            "hourglass": True,
            "throat_length_mm": 4.0,
            "min_flare_mm": 0.3,
        }
        p50_ok, r50_ok = _run_func49([base_bushing], "bushing_ok")
        assert p50_ok.returncode == 0 and r50_ok.get("verdict") == "PASS", f"T50a robust hourglass bushing failed: {p50_ok.returncode} {r50_ok}"
        b50_m = r50_ok["functional_contracts"][0]
        assert b50_m["wall_ok_pct"] >= 75.0 and b50_m["end_neg_r_mm"] >= b50_m["throat_r_mm"] + 0.3 and b50_m["end_pos_r_mm"] >= b50_m["throat_r_mm"] + 0.3, f"T50a bad metrics: {b50_m}"

        p50_thin, r50_thin = _run_func49([{**base_bushing, "part_step": "bushing_paper_thin.step", "hourglass": False}], "bushing_thin")
        assert p50_thin.returncode == 2 and "PAPER_THIN_BUSHING_WALL" in json.dumps(r50_thin), f"T50b paper-thin bushing not vetoed: {p50_thin.returncode} {r50_thin}"

        p50_noh, r50_noh = _run_func49([{**base_bushing, "part_step": "bushing_straight.step", "hourglass": True}], "bushing_no_hg")
        assert p50_noh.returncode == 2 and "MISSING_HOURGLASS_TAPER" in json.dumps(r50_noh), f"T50c straight bushing missing hourglass not vetoed: {p50_noh.returncode} {r50_noh}"

        # T50d: verify direct Python import signature audit_functional_contracts(spec_path, base_dir)
        p50_api = subprocess.run([
            occt_py44, "-c",
            f"import sys; sys.path.insert(0, {scripts_dir!r}); from dfa_fastener_access_auditor import audit_functional_contracts; "
            f"r = audit_functional_contracts({os.path.join(ws49, 'specs', 'func_bushing_ok.json')!r}, {ws49!r}); "
            "assert r['verdict'] == 'PASS' and r['total'] == 1; print('API_T50_OK')"
        ], capture_output=True, text=True)
        assert p50_api.returncode == 0 and "API_T50_OK" in p50_api.stdout, f"T50d direct API failed: {p50_api.stdout} {p50_api.stderr}"
        print("[PASS] T50 v5.0.5 Functional bushing_guide OK (robust hourglass PASS, paper-thin wall VETO, missing hourglass VETO, direct API OK)")

        # 51. v5.0.6 DFM `horizontal_edge_waivers` (strict anti-cheat under MINIMAL_INTERNAL_SUPPORTS) + OCCT < 2s perf regression
        ws51 = os.path.join(tmp, "proj_t51")
        sub51 = os.path.join(ws51, "build", "parts")
        os.makedirs(sub51, exist_ok=True)
        os.makedirs(os.path.join(ws51, "specs"), exist_ok=True)
        lip_step = os.path.join(sub51, "GrooveLip.step")
        big_lip_step = os.path.join(sub51, "BigGrooveLip.step")
        complex_bushing_step = os.path.join(sub51, "ComplexBushing.step")
        occt_t51 = "\n".join([
            "import math",
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeSphere",
            "from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse, BRepAlgoAPI_Cut",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "from OCP.TopExp import TopExp_Explorer",
            "from OCP.TopAbs import TopAbs_FACE",
            "from OCP.gp import gp_Pnt, gp_Ax2, gp_Dir",
            "def _wr(sh, path):",
            "    wr = STEPControl_Writer(); wr.Transfer(sh, STEPControl_AsIs); wr.Write(path)",
            "base = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(60, 12, 30)).Shape()",
            "lip = BRepPrimAPI_MakeBox(gp_Pnt(10, -3, 16), gp_Pnt(50, 0, 24)).Shape()",
            f"_wr(BRepAlgoAPI_Fuse(base, lip).Shape(), {lip_step!r})",
            "big_lip = BRepPrimAPI_MakeBox(gp_Pnt(10, -8, 16), gp_Pnt(50, 0, 24)).Shape()",
            f"_wr(BRepAlgoAPI_Fuse(base, big_lip).Shape(), {big_lip_step!r})",
            "# Complex ~380-face bushing for OCCT ray-intersector < 2s perf regression",
            "ax_o = gp_Ax2(gp_Pnt(0, 0, -10.0), gp_Dir(0, 0, 1))",
            "cb = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(ax_o, 24.0, 20.0).Shape(), BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -11.0), gp_Dir(0, 0, 1)), 10.1, 22.0).Shape()).Shape()",
            "cb = BRepAlgoAPI_Cut(cb, BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 2.0), gp_Dir(0, 0, 1)), 10.1, 10.95, 8.5).Shape()).Shape()",
            "cb = BRepAlgoAPI_Cut(cb, BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, -2.0), gp_Dir(0, 0, -1)), 10.1, 10.95, 8.5).Shape()).Shape()",
            "for i in range(60):",
            "    ang = i * (2.0 * math.pi / 60.0)",
            "    z = -6.0 + (i % 4) * 4.0",
            "    cb = BRepAlgoAPI_Cut(cb, BRepPrimAPI_MakeSphere(gp_Pnt(20.0 * math.cos(ang), 20.0 * math.sin(ang), z), 1.4).Shape()).Shape()",
            "for i in range(36):",
            "    ang = i * (2.0 * math.pi / 36.0)",
            "    bx, by = 16.0 * math.cos(ang), 16.0 * math.sin(ang)",
            "    cb = BRepAlgoAPI_Cut(cb, BRepPrimAPI_MakeBox(gp_Pnt(bx - 0.6, by - 0.6, -10.5), gp_Pnt(bx + 0.6, by + 0.6, -8.5)).Shape()).Shape()",
            "nf = 0; ex = TopExp_Explorer(cb, TopAbs_FACE)",
            "while ex.More(): nf += 1; ex.Next()",
            f"_wr(cb, {complex_bushing_step!r})",
            "print(f'OCCT_T51_OK faces={nf}')",
        ])
        p51_gen = subprocess.run([occt_py44, "-c", occt_t51], capture_output=True, text=True)
        assert p51_gen.returncode == 0 and "OCCT_T51_OK" in p51_gen.stdout, f"T51 STEP gen failed: {p51_gen.stdout} {p51_gen.stderr}"

        subprocess.run([sys.executable, spec_mgr, "add-cr", "--workspace", ws51, "--part", "GrooveLip", "--title", "Approved 90-deg straight seal groove edge", "--impact", "TARGETED", "--test", "check groove edge waiver"], check=True, capture_output=True, text=True)

        def _run_dfm51(step_p, entry_dict, tag, extra_args=None):
            plan_p = os.path.join(sub51, f"plan_{tag}.json")
            out_p = os.path.join(sub51, f"out_{tag}.json")
            with open(plan_p, "w", encoding="utf-8") as fp:
                json.dump({"parts": [entry_dict]}, fp)
            cmd = [occt_py44, dfm_sc, step_p, "--plan", plan_p, "--json", out_p] + (extra_args or [])
            pr = subprocess.run(cmd, capture_output=True, text=True)
            rpt = json.load(open(out_p, encoding="utf-8")) if os.path.isfile(out_p) else {}
            return pr, rpt

        base_entry51 = {
            "part_id": "GrooveLip",
            "step_file": "GrooveLip.step",
            "process": "sla",
            "build_axis": "+Z",
            "supports_policy": "MINIMAL_INTERNAL_SUPPORTS",
            "human_approved_waiver": True,
        }
        valid_w51 = {
            "name": "groove_edge_waiver",
            "cr_id": "CR-001",
            "human_approved": True,
            "rationale": "Approved straight 90-deg groove bottom edge",
            "max_length_mm": 40.0,
            "tolerance_mm": 1.5,
            "bbox_mm": [10.0, -4.0, 15.0, 50.0, -2.0, 17.0],
        }

        # T51a: baseline under MINIMAL_INTERNAL_SUPPORTS WITHOUT horizontal_edge_waivers -> HARD VETO
        pr51a, r51a = _run_dfm51(lip_step, base_entry51, "base")
        assert pr51a.returncode == 2 and r51a.get("verdict") == "VETO", f"T51a baseline should VETO: {pr51a.returncode} {r51a.get('veto_reasons')}"
        assert any(he["kind"] == "HORIZONTAL_FLAT_START_EDGE" and he["severity"] == "VETO" for he in r51a.get("horizontal_midair_edges", [])), f"T51a missing HEDGE VETO: {r51a.get('horizontal_midair_edges')}"

        # T51a2: CR-001 exists WITHOUT human_approved_waiver -> HARD VETO (v2.3.2 anti-cheat)
        pr51_unapp_cr, r51_unapp_cr = _run_dfm51(lip_step, {**base_entry51, "horizontal_edge_waivers": [valid_w51]}, "unapp_cr_ticket")
        assert pr51_unapp_cr.returncode == 2 and r51_unapp_cr.get("verdict") == "VETO", f"T51a2 unapproved CR bypassed VETO: {pr51_unapp_cr.returncode} {r51_unapp_cr.get('waived_horizontal_edges')}"
        assert any("cr_missing_human_approved_waiver" in str(rj.get("reason", "")) for rj in r51_unapp_cr.get("rejected_horizontal_edge_waivers", [])), f"T51a2 missing reason: {r51_unapp_cr.get('rejected_horizontal_edge_waivers')}"

        # Approve human_approved_waiver on CR-001 for positive T51b cases
        cr51_path = os.path.join(ws51, "specs", "CHANGE_REQUESTS.json")
        cr51_doc = json.load(open(cr51_path, encoding="utf-8"))
        cr51_doc["tickets"][0]["human_approved_waiver"] = True
        with open(cr51_path, "w", encoding="utf-8") as fp:
            json.dump(cr51_doc, fp, indent=2)

        # T51b: positive valid waiver under MINIMAL_INTERNAL_SUPPORTS -> PASS + waived_horizontal_edges recorded, AND 250 mm² cap preserved
        pr51b, r51b = _run_dfm51(lip_step, {**base_entry51, "horizontal_edge_waivers": [valid_w51]}, "valid")
        assert pr51b.returncode == 0 and r51b.get("verdict") == "PASS", f"T51b valid waiver failed: {pr51b.returncode} {r51b.get('veto_reasons')} {r51b.get('rejected_horizontal_edge_waivers')}"
        wh51 = r51b.get("waived_horizontal_edges", [])
        assert len(wh51) == 1 and wh51[0]["name"] == "groove_edge_waiver" and wh51[0]["cr_id"] == "CR-001" and wh51[0]["cr_verified_in_specs"] is True, f"T51b bad waived_horizontal_edges: {wh51}"
        assert r51b.get("tool", "").endswith("v2.3.2"), f"T51b bad version: {r51b.get('tool')}"

        pr51_cap, r51_cap = _run_dfm51(big_lip_step, {
            **base_entry51,
            "part_id": "BigGrooveLip",
            "step_file": "BigGrooveLip.step",
            "horizontal_edge_waivers": [{**valid_w51, "bbox_mm": [10.0, -9.0, 15.0, 50.0, -7.0, 17.0]}],
        }, "cap_250")
        assert pr51_cap.returncode == 2 and r51_cap.get("verdict") == "VETO" and len(r51_cap.get("waived_horizontal_edges", [])) == 1, f"T51b 250 mm² cap was raised or HEDGE not waived: rc={pr51_cap.returncode} veto={r51_cap.get('veto_reasons')}"

        # T51c: negative anti-cheat cases — EVERY one MUST HARD VETO (EXIT 2)!
        neg51 = [
            ("out_of_bbox", {**base_entry51, "horizontal_edge_waivers": [{**valid_w51, "bbox_mm": [0.0, 5.0, 15.0, 8.0, 8.0, 17.0]}]}),
            ("length_exceeded", {**base_entry51, "horizontal_edge_waivers": [{**valid_w51, "max_length_mm": 25.0}]}),
            ("length_over_80", {**base_entry51, "horizontal_edge_waivers": [{**valid_w51, "max_length_mm": 85.0}]}),
            ("tol_over_2_5", {**base_entry51, "horizontal_edge_waivers": [{**valid_w51, "tolerance_mm": 3.0}]}),
            ("fake_cr_id", {**base_entry51, "horizontal_edge_waivers": [{**valid_w51, "cr_id": "CR-999"}]}),
            ("missing_cr_id", {**base_entry51, "horizontal_edge_waivers": [{k: v for k, v in valid_w51.items() if k != "cr_id"}]}),
            ("waiver_not_approved", {**base_entry51, "horizontal_edge_waivers": [{**valid_w51, "human_approved": False}]}),
            ("plan_no_waiver", {**base_entry51, "human_approved_waiver": False, "horizontal_edge_waivers": [valid_w51]}),
            ("plan_missing_waiver", {**{k: v for k, v in base_entry51.items() if k != "human_approved_waiver"}, "horizontal_edge_waivers": [valid_w51]}),
            ("wrong_policy", {**base_entry51, "supports_policy": "NO_SUPPORTS", "horizontal_edge_waivers": [valid_w51]}),
        ]
        for tag, ent in neg51:
            pr_n, r_n = _run_dfm51(lip_step, ent, f"neg_{tag}")
            assert pr_n.returncode == 2 and r_n.get("verdict") == "VETO", f"T51c negative '{tag}' bypassed VETO: rc={pr_n.returncode} waived={r_n.get('waived_horizontal_edges')} rej={r_n.get('rejected_horizontal_edge_waivers')}"

        # T51d: isolated workspace without specs/CHANGE_REQUESTS.json
        iso51 = os.path.join(tmp, "proj_t51_nospecs")
        os.makedirs(iso51, exist_ok=True)
        iso51_step = os.path.join(iso51, "GrooveLip.step")
        with open(lip_step, "rb") as src_f, open(iso51_step, "wb") as dst_f:
            dst_f.write(src_f.read())

        def _run_iso51(w_dict, tag, extra_args=None):
            plan_p = os.path.join(iso51, f"plan_{tag}.json")
            out_p = os.path.join(iso51, f"out_{tag}.json")
            with open(plan_p, "w", encoding="utf-8") as fp:
                json.dump({"parts": [{**base_entry51, "horizontal_edge_waivers": [w_dict]}]}, fp)
            cmd = [occt_py44, dfm_sc, iso51_step, "--plan", plan_p, "--json", out_p] + (extra_args or [])
            pr = subprocess.run(cmd, capture_output=True, text=True)
            rpt = json.load(open(out_p, encoding="utf-8")) if os.path.isfile(out_p) else {}
            return pr, rpt

        w_no_rat = {k: v for k, v in valid_w51.items() if k != "rationale"}
        pr_i1, r_i1 = _run_iso51(w_no_rat, "no_rat")
        assert pr_i1.returncode == 2 and r_i1.get("verdict") == "VETO", f"T51d no-specs without rationale bypassed VETO: {r_i1.get('rejected_horizontal_edge_waivers')}"
        pr_i2, r_i2 = _run_iso51(valid_w51, "with_rat")
        assert pr_i2.returncode == 0 and r_i2.get("verdict") == "PASS" and r_i2["waived_horizontal_edges"][0]["cr_verified_in_specs"] is False and r_i2["waived_horizontal_edges"][0]["cr_source"] == "ISOLATED_NO_SPECS_FILE", f"T51d no-specs with rationale failed: {r_i2.get('veto_reasons')}"
        assert r_i2.get("horizontal_edge_cr_source") == "ISOLATED_NO_SPECS_FILE", f"T51d bad cr_source: {r_i2.get('horizontal_edge_cr_source')}"
        pr_i3, r_i3 = _run_iso51(valid_w51, "miss_specs", extra_args=["--specs-dir", os.path.join(iso51, "missing_specs")])
        assert pr_i3.returncode == 2 and r_i3.get("verdict") == "VETO", f"T51d missing --specs-dir bypassed VETO: {r_i3}"

        # T51e: OCCT perf regression (< 2.0 s on ~300+ face complex bushing) & zero project leaks
        fc51 = os.path.join(ws51, "specs", "func_perf.json")
        with open(fc51, "w", encoding="utf-8") as fp:
            json.dump({"checks": [{
                "type": "bushing_guide",
                "name": "complex_guide_sleeve",
                "part_step": complex_bushing_step,
                "center": [0.0, 0.0, 0.0],
                "axis": [0.0, 0.0, 1.0],
                "tube_radius_mm": 10.0,
                "length_mm": 20.0,
                "min_wall_mm": 2.5,
                "hourglass": True,
                "throat_length_mm": 4.0,
                "min_flare_mm": 0.3,
            }]}, fp)
        p51_perf = subprocess.run([
            occt_py44, "-c",
            f"import sys, time; sys.path.insert(0, {scripts_dir!r}); from dfa_fastener_access_auditor import audit_functional_contracts; "
            f"t0 = time.perf_counter(); r = audit_functional_contracts({fc51!r}, {ws51!r}); dt = time.perf_counter() - t0; "
            "print(f'PERF_T51 dt={dt:.3f}s verdict={r[\"verdict\"]} wall={r[\"results\"][0][\"wall_ok_pct\"]}'); "
            "assert r['verdict'] == 'PASS' and dt < 2.0, f'T51e slow or fail: dt={dt:.3f}s r={r}'"
        ], capture_output=True, text=True)
        assert p51_perf.returncode == 0 and "PERF_T51" in p51_perf.stdout, f"T51e perf regression failed: {p51_perf.stdout} {p51_perf.stderr}"
        for rel51 in ("scripts/dfa_fastener_access_auditor.py", "scripts/dfm_geometry_auditor.py"):
            txt51 = open(os.path.join(plugin_root, rel51), encoding="utf-8").read()
            hits51 = [tok for tok in leak_tokens if tok in txt51]
            assert not hits51, f"T51e project leak {hits51} in {rel51}"
        print(f"[PASS] T51 v5.0.6 DFM horizontal_edge_waivers + OCCT intersector perf OK ({p51_perf.stdout.strip()})")

        # 52. v5.0.7 DFM untruncated max_flat_cluster_mm2 (>15 non-flat clusters) + hardened CHANGE_REQUESTS.json verifier
        ws52 = os.path.join(tmp, "proj_t52")
        sub52 = os.path.join(ws52, "cad")
        specs52 = os.path.join(ws52, "specs")
        os.makedirs(sub52, exist_ok=True)
        os.makedirs(specs52, exist_ok=True)

        # T52a: build a single solid with 18 non-flat 55° overhang clusters (~44 mm² each) + 1 smaller flat 90° cluster (~31 mm²)
        t52_step = os.path.join(sub52, "ManyOverhangs.step")
        occt_t52 = "\n".join([
            "import math",
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakePrism",
            "from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace",
            "from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse",
            "from OCP.gp import gp_Pnt, gp_Vec",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "s = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(330, 32, 3)).Shape()",
            "dz = 6.0 * math.tan(math.radians(35.0))",  # overhang from vertical = 55 deg (non-flat: < 70 deg)
            "for i in range(18):",
            "    x0 = 5.0 + 16.0 * i",
            "    col = BRepPrimAPI_MakeBox(gp_Pnt(x0, 22.0, 2.0), gp_Pnt(x0 + 6.0, 28.0, 20.0)).Shape()",
            "    s = BRepAlgoAPI_Fuse(s, col).Shape()",
            "    poly = BRepBuilderAPI_MakePolygon()",
            "    for p in [(x0, 22.0, 14.0), (x0, 16.0, 14.0 + dz), (x0, 16.0, 20.0), (x0, 22.0, 20.0)]:",
            "        poly.Add(gp_Pnt(*p))",
            "    poly.Close()",
            "    w = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(poly.Wire()).Face(), gp_Vec(6.0, 0.0, 0.0)).Shape()",
            "    s = BRepAlgoAPI_Fuse(s, w).Shape()",
            "# 1 smaller flat 90-deg underside ceiling (~31.4 mm²) at x=[301.2, 306.8], y=[16.0, 21.6], z=16.0",
            "col_f = BRepPrimAPI_MakeBox(gp_Pnt(301.2, 21.6, 2.0), gp_Pnt(306.8, 28.0, 20.0)).Shape()",
            "shelf = BRepPrimAPI_MakeBox(gp_Pnt(301.2, 16.0, 16.0), gp_Pnt(306.8, 22.0, 20.0)).Shape()",
            "s = BRepAlgoAPI_Fuse(s, col_f).Shape()",
            "s = BRepAlgoAPI_Fuse(s, shelf).Shape()",
            "wr = STEPControl_Writer()",
            "wr.Transfer(s, STEPControl_AsIs)",
            f"wr.Write({t52_step!r})",
            "print('OCCT_T52_OK')",
        ])
        p52_gen = subprocess.run([occt_py44, "-c", occt_t52], capture_output=True, text=True)
        assert p52_gen.returncode == 0 and "OCCT_T52_OK" in p52_gen.stdout, f"T52 STEP gen failed: {p52_gen.stdout} {p52_gen.stderr}"

        p52a = subprocess.run([
            occt_py44, "-c",
            f"import json, sys; sys.path.insert(0, {scripts_dir!r}); "
            "from occt_backend import FreeCAD, Part; "
            "import dfm_geometry_auditor as dfm; "
            f"sh = Part.read({t52_step!r}); "
            "oh = dfm.audit_overhangs(sh, FreeCAD.Vector(0, 0, 1), max_overhang_deg=45.0, tess_tol=0.25); "
            "print(json.dumps(oh)); "
            "assert oh['flat_clusters_count'] >= 1, f'missing flat cluster: {oh}'; "
            "assert oh['max_flat_cluster_mm2'] >= 28.0, f'max_flat_cluster_mm2 truncated/wrong: {oh}'; "
            "assert len(oh['clusters']) > 15, f'flat cluster should be appended past top 15: len={len(oh[\"clusters\"])}'; "
            "assert any(c['is_flat_ceiling'] and c['area_mm2'] >= 28.0 for c in oh['clusters']), f'flat cluster missing from JSON clusters: {oh[\"clusters\"]}'; "
            "assert dfm._get_max_flat_cluster_mm2({'max_flat_cluster_mm2': 31.36, 'clusters': []}) == 31.36; "
            "assert dfm._get_max_flat_cluster_mm2({'clusters': [{'is_flat_ceiling': True, 'area_mm2': 19.5}]}) == 19.5; "
            "assert dfm._ticket_matches_part({'part': '06_Wing'}, ['Wing_Main_NACA2412_V5'])[0] is True; "
            "assert dfm._ticket_matches_part({'part': 'Pod_Fairing'}, ['Pod_Fairing_V5'])[0] is True; "
            "assert dfm._ticket_matches_part({'part': 'Tank', 'coupled_parts': ['BracketLug']}, ['BracketLug'])[0] is True; "
            "assert dfm._ticket_matches_part({'part': 'Tank'}, ['Bracket'])[0] is False; "
            "assert dfm._ticket_matches_part({'part': 'Part_01'}, ['Part_02'])[0] is False; "
            "assert dfm._ticket_matches_part({'part': 'V1'}, ['BracketLug'])[0] is False; "
            "print('T52A_OK')"
        ], capture_output=True, text=True)
        assert p52a.returncode == 0 and "T52A_OK" in p52a.stdout, f"T52a failed: {p52a.stdout} {p52a.stderr}"

        # T52b: hardened CHANGE_REQUESTS.json anti-cheat on BOTH supported_island_zones AND horizontal_edge_waivers
        def _write_cr52(tickets):
            with open(os.path.join(specs52, "CHANGE_REQUESTS.json"), "w", encoding="utf-8") as fp:
                json.dump({"tickets": tickets}, fp, indent=2)

        def _run_dfm52(step_p, entry_dict, tag, extra_args=None):
            plan_p = os.path.join(sub52, f"plan_{tag}.json")
            out_p = os.path.join(sub52, f"out_{tag}.json")
            with open(plan_p, "w", encoding="utf-8") as fp:
                json.dump({"parts": [entry_dict]}, fp)
            cmd = [occt_py44, dfm_sc, step_p, "--plan", plan_p, "--json", out_p] + (extra_args if extra_args is not None else ["--specs-dir", specs52])
            pr = subprocess.run(cmd, capture_output=True, text=True)
            rpt = json.load(open(out_p, encoding="utf-8")) if os.path.isfile(out_p) else {}
            return pr, rpt

        z52 = {
            "name": "lug_tab_support",
            "cr_id": "CR-010",
            "human_approved": True,
            "rationale": "Explicit vertical support under hanging lug",
            "bbox_mm": [17.0, -1.0, 11.0, 31.0, 8.0, 13.5],
            "max_area_mm2": 120.0,
            "tolerance_mm": 0.5,
        }
        w52 = {**valid_w51, "cr_id": "CR-010"}

        # First: auto-discovered specs/ directory exists WITHOUT CHANGE_REQUESTS.json -> STRICT VETO (never falls back to ISOLATED_NO_SPECS_FILE)
        ws52_empty = os.path.join(tmp, "proj_t52_emptyspecs")
        sub52_empty = os.path.join(ws52_empty, "cad")
        os.makedirs(sub52_empty, exist_ok=True)
        os.makedirs(os.path.join(ws52_empty, "specs"), exist_ok=True)
        lug52_empty = os.path.join(sub52_empty, "BracketLug.step")
        lip52_empty = os.path.join(sub52_empty, "GrooveLip.step")
        for src_p, dst_p in ((lug_step, lug52_empty), (lip_step, lip52_empty)):
            with open(src_p, "rb") as sf, open(dst_p, "wb") as df:
                df.write(sf.read())
        pr52_nsf_z, r52_nsf_z = _run_dfm52(lug52_empty, {**base_entry48, "supported_island_zones": [z52]}, "specs_dir_no_file_z", extra_args=[])
        pr52_nsf_w, r52_nsf_w = _run_dfm52(lip52_empty, {**base_entry51, "horizontal_edge_waivers": [w52]}, "specs_dir_no_file_w", extra_args=[])
        assert pr52_nsf_z.returncode == 2 and r52_nsf_z.get("verdict") == "VETO", f"T52b specs/ missing CR file bypassed (island): {r52_nsf_z.get('rejected_supported_island_zones')}"
        assert any("without CHANGE_REQUESTS.json" in str(r.get("reason", "")) for r in r52_nsf_z.get("rejected_supported_island_zones", [])), f"T52b wrong reason (island): {r52_nsf_z.get('rejected_supported_island_zones')}"
        assert pr52_nsf_w.returncode == 2 and r52_nsf_w.get("verdict") == "VETO", f"T52b specs/ missing CR file bypassed (hedge): {r52_nsf_w.get('rejected_horizontal_edge_waivers')}"
        assert any("without CHANGE_REQUESTS.json" in str(r.get("reason", "")) for r in r52_nsf_w.get("rejected_horizontal_edge_waivers", [])), f"T52b wrong reason (hedge): {r52_nsf_w.get('rejected_horizontal_edge_waivers')}"

        cr_neg_matrix = [
            ("no_human_waiver_flag", {"id": "CR-010", "part": "BracketLug", "coupled_parts": ["GrooveLip"], "status": "OPEN"}, "cr_missing_human_approved_waiver"),
            ("status_rejected", {"id": "CR-010", "part": "BracketLug", "coupled_parts": ["GrooveLip"], "status": "REJECTED", "human_approved_waiver": True}, "REJECTED"),
            ("status_wontfix", {"id": "CR-010", "part": "BracketLug", "coupled_parts": ["GrooveLip"], "status": "WONTFIX", "human_approved_waiver": True}, "WONTFIX"),
            ("status_closed_rejected", {"id": "CR-010", "part": "BracketLug", "coupled_parts": ["GrooveLip"], "status": "CLOSED_REJECTED", "human_approved_waiver": True}, "CLOSED_REJECTED"),
            ("status_cancelled", {"id": "CR-010", "part": "BracketLug", "coupled_parts": ["GrooveLip"], "status": "CANCELLED", "human_approved_waiver": True}, "CANCELLED"),
            ("wrong_part", {"id": "CR-010", "part": "Tank", "status": "OPEN", "human_approved_waiver": True}, "cr_part_mismatch"),
        ]
        for tag, ticket, expect_tok in cr_neg_matrix:
            _write_cr52([ticket])
            prz, rz = _run_dfm52(lug_step, {**base_entry48, "supported_island_zones": [z52]}, f"z_{tag}")
            prw, rw = _run_dfm52(lip_step, {**base_entry51, "horizontal_edge_waivers": [w52]}, f"w_{tag}")
            assert prz.returncode == 2 and rz.get("verdict") == "VETO" and any(expect_tok in str(r.get("reason", "")) for r in rz.get("rejected_supported_island_zones", [])), (
                f"T52b island '{tag}' failed: rc={prz.returncode} rej={rz.get('rejected_supported_island_zones')}"
            )
            assert prw.returncode == 2 and rw.get("verdict") == "VETO" and any(expect_tok in str(r.get("reason", "")) for r in rw.get("rejected_horizontal_edge_waivers", [])), (
                f"T52b hedge '{tag}' failed: rc={prw.returncode} rej={rw.get('rejected_horizontal_edge_waivers')}"
            )

        # Positive: human_approved=True (alt key) + VERIFIED_3D + coupled_parts match -> BOTH PASS
        _write_cr52([{"id": "CR-010", "part": "BracketLug", "coupled_parts": ["GrooveLip"], "status": "VERIFIED_3D", "human_approved": True}])
        prz_ok, rz_ok = _run_dfm52(lug_step, {**base_entry48, "supported_island_zones": [z52]}, "z_ok_alt")
        prw_ok, rw_ok = _run_dfm52(lip_step, {**base_entry51, "horizontal_edge_waivers": [w52]}, "w_ok_alt")
        assert prz_ok.returncode == 0 and rz_ok.get("verdict") == "PASS", f"T52b island valid alt failed: {rz_ok.get('veto_reasons')} {rz_ok.get('rejected_supported_island_zones')}"
        assert prw_ok.returncode == 0 and rw_ok.get("verdict") == "PASS", f"T52b hedge valid alt failed: {rw_ok.get('veto_reasons')} {rw_ok.get('rejected_horizontal_edge_waivers')}"

        print("[PASS] T52 v5.0.7 DFM untruncated max_flat_cluster_mm2 (>15 non-flat) + hardened CHANGE_REQUESTS.json anti-cheat OK")

        # 53. v5.0.8 run_cad_gates null-safe review ledger (no AttributeError on visual_surface=null)
        #     + BRepGProp.VolumeProperties_s(..., 1e-4) adaptive quadrature precision across all call sites
        ws53 = os.path.join(tmp, "proj_t53")
        sub53 = os.path.join(ws53, "cad")
        os.makedirs(sub53, exist_ok=True)
        box53_step = os.path.join(sub53, "Box53.step")
        bsp53_step = os.path.join(sub53, "Bsp53.step")
        occt_t53_gen = "\n".join([
            "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeRevol",
            "from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace",
            "from OCP.GeomAPI import GeomAPI_PointsToBSpline",
            "from OCP.TColgp import TColgp_Array1OfPnt",
            "from OCP.gp import gp_Pnt, gp_Ax1, gp_Dir",
            "from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs",
            "box = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(30, 20, 10)).Shape()",
            "w1 = STEPControl_Writer(); w1.Transfer(box, STEPControl_AsIs); w1.Write(" + repr(box53_step) + ")",
            "arr = TColgp_Array1OfPnt(1, 5)",
            "for i, (r, z) in enumerate([(8, 0), (14, 10), (16, 25), (12, 40), (6, 50)], 1):",
            "    arr.SetValue(i, gp_Pnt(r, 0, z))",
            "bs = GeomAPI_PointsToBSpline(arr).Curve()",
            "e1 = BRepBuilderAPI_MakeEdge(bs).Edge()",
            "e2 = BRepBuilderAPI_MakeEdge(gp_Pnt(6, 0, 50), gp_Pnt(0, 0, 50)).Edge()",
            "e3 = BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 50), gp_Pnt(0, 0, 0)).Edge()",
            "e4 = BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 0), gp_Pnt(8, 0, 0)).Edge()",
            "f = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(e1, e2, e3, e4).Wire()).Face()",
            "bsp = BRepPrimAPI_MakeRevol(f, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))).Shape()",
            "w2 = STEPControl_Writer(); w2.Transfer(bsp, STEPControl_AsIs); w2.Write(" + repr(bsp53_step) + ")",
            "print('OCCT_T53_GEN_OK')",
        ])
        p53_gen = subprocess.run([occt_py44, "-c", occt_t53_gen], capture_output=True, text=True)
        assert p53_gen.returncode == 0 and "OCCT_T53_GEN_OK" in p53_gen.stdout, f"T53 STEP gen failed: {p53_gen.stdout} {p53_gen.stderr}"

        sha53 = hashlib.sha256(open(box53_step, "rb").read()).hexdigest()
        parts53 = [{"part_id": "Box53", "step_file": "cad/Box53.step", "process": "SLA", "build_axis": "+Z", "supports_policy": "ZERO_SUPPORT", "internal_hidden": False, "fastener_free": False}]
        with open(os.path.join(ws53, "print_manufacturing_plan.json"), "w", encoding="utf-8") as fp:
            json.dump({"parts": parts53}, fp)
        ledger53_path = os.path.join(ws53, "cad_review_ledger.json")
        with open(ledger53_path, "w", encoding="utf-8") as fp:
            json.dump({
                "parts": {
                    "Box53": {
                        "step_sha256": sha53,
                        "builder_agent": None,
                        "change_gate": None,
                        "visual_surface": None,
                        "independent_dfa": None,
                        "retrospective": {"verdict": "PASS", "reviewer_agent": "cad-workflow-retrospective"},
                    }
                }
            }, fp)

        ok53_full, r53_full = gates_mod.run_review_ledger_gate(ws53, parts53, require_reviews=True, fast_track=False)
        assert ok53_full is False and r53_full.get("status") == "VETO", f"T53a expected VETO on null reviews: {r53_full}"
        errs53_full = r53_full["failed"][0]["errors"]
        assert "MISSING_REVIEW:visual_surface" in errs53_full and "VISUAL_SURFACE_NOT_PASS" in errs53_full, f"T53a missing visual_surface VETO: {errs53_full}"
        assert "MISSING_REVIEW:change_gate" in errs53_full and "MISSING_REVIEW:independent_dfa" in errs53_full, f"T53a missing cg/idfa VETO: {errs53_full}"

        ok53_ft, r53_ft = gates_mod.run_review_ledger_gate(ws53, parts53, require_reviews=False, fast_track=True)
        assert ok53_ft is False and r53_ft.get("status") == "VETO", f"T53b expected fast-track VETO on null visual_surface: {r53_ft}"
        errs53_ft = r53_ft["failed"][0]["errors"]
        assert "MISSING_REVIEW:visual_surface" in errs53_ft and "VISUAL_SURFACE_NOT_PASS" in errs53_ft, f"T53b missing visual_surface VETO: {errs53_ft}"

        # CLI end-to-end check: structured VETO exit != 0 with zero Traceback / AttributeError
        out53_json = os.path.join(ws53, "gates_out53.json")
        env53 = os.environ.copy()
        env53["CAD_OCCT_PYTHON"] = occt_py44
        p53_cli = subprocess.run(
            [sys.executable, gates_sc, "--project", ws53, "--require-reviews", "--skip-cots", "--no-cache", "--json", out53_json],
            capture_output=True, text=True, env=env53,
        )
        combined53 = (p53_cli.stdout or "") + (p53_cli.stderr or "")
        assert p53_cli.returncode != 0, f"T53c CLI must exit non-zero on null visual_surface: rc={p53_cli.returncode} {combined53}"
        assert "Traceback" not in combined53 and "AttributeError" not in combined53, f"T53c CLI crashed with traceback: {combined53}"
        assert os.path.isfile(out53_json), f"T53c missing structured JSON report: {combined53}"
        g53 = json.load(open(out53_json, encoding="utf-8"))
        assert g53.get("verdict") == "VETO", f"T53c expected verdict=VETO: {g53}"
        g53_errs = g53.get("gates", {}).get("review_ledger", {}).get("failed", [{}])[0].get("errors", [])
        assert "MISSING_REVIEW:visual_surface" in g53_errs and "VISUAL_SURFACE_NOT_PASS" in g53_errs, f"T53c unexpected gate4 errors: {g53}"

        # Also guard null `parts` and non-dict top-level ledger
        with open(ledger53_path, "w", encoding="utf-8") as fp:
            json.dump({"parts": None}, fp)
        ok53_np, r53_np = gates_mod.run_review_ledger_gate(ws53, parts53, require_reviews=True, fast_track=False)
        assert ok53_np is False and r53_np.get("failed", [{}])[0].get("errors") == ["NO_LEDGER_ENTRY"], f"T53d null parts failed: {r53_np}"
        with open(ledger53_path, "w", encoding="utf-8") as fp:
            json.dump(["not", "a", "dict"], fp)
        ok53_nd, r53_nd = gates_mod.run_review_ledger_gate(ws53, parts53, require_reviews=True, fast_track=False)
        assert ok53_nd is False and r53_nd.get("status") == "VETO", f"T53d non-dict ledger failed: {r53_nd}"

        # Verify ALL BRepGProp.VolumeProperties_s call sites pass explicit eps=1e-4
        vp_sites = []
        for fn53 in sorted(os.listdir(scripts_dir)):
            if not fn53.endswith(".py"):
                continue
            for lno53, line53 in enumerate(open(os.path.join(scripts_dir, fn53), encoding="utf-8"), 1):
                if "BRepGProp.VolumeProperties_s(" in line53:
                    vp_sites.append((fn53, lno53, line53.strip()))
                    assert re.search(r"BRepGProp\.VolumeProperties_s\([^)]*,\s*1e-4\s*\)", line53), (
                        f"T53e bare/missing 1e-4 VolumeProperties_s at {fn53}:{lno53}: {line53.strip()}"
                    )
        assert len(vp_sites) >= 3, f"T53e expected >=3 VolumeProperties_s sites, found {vp_sites}"

        # Runtime check of occt_backend.Volume against direct VolumeProperties_s(..., 1e-4)
        p53_vol = subprocess.run([
            occt_py44, "-c",
            f"import sys; sys.path.insert(0, {scripts_dir!r}); "
            "from occt_backend import Part; "
            "from OCP.BRepGProp import BRepGProp; from OCP.GProp import GProp_GProps; "
            f"b = Part.read({box53_step!r}); "
            "assert abs(b.Volume - 6000.0) <= 0.6, f'box vol mismatch: {b.Volume}'; "
            f"s = Part.read({bsp53_step!r}); "
            "p = GProp_GProps(); BRepGProp.VolumeProperties_s(s._shape, p, 1e-4); "
            "ref = abs(float(p.Mass())); "
            "assert abs(s.Volume - ref) <= 1e-6, f'bspline vol mismatch: {s.Volume} vs {ref}'; "
            "print(f'T53_VOL_OK box={b.Volume:.3f} bsp={s.Volume:.3f}')"
        ], capture_output=True, text=True)
        assert p53_vol.returncode == 0 and "T53_VOL_OK" in p53_vol.stdout, f"T53e runtime vol check failed: {p53_vol.stdout} {p53_vol.stderr}"

        for rel53 in ("scripts/run_cad_gates.py", "scripts/occt_backend.py", "scripts/cad_hardware_library.py"):
            txt53 = open(os.path.join(plugin_root, rel53), encoding="utf-8").read()
            hits53 = [tok for tok in leak_tokens if tok in txt53]
            assert not hits53, f"T53f project leak {hits53} in {rel53}"

        print(f"[PASS] T53 v5.0.8 null-safe ledger (no AttributeError on visual_surface=null) + VolumeProperties_s(eps=1e-4) OK ({len(vp_sites)} sites, {p53_vol.stdout.strip()})")

        # =====================================================================
        # T54: v6.0.0 verify_final_sc.py direct OCCT verification on synthetic .sc ZIPs
        # =====================================================================
        verify_sc = os.path.join(scripts_dir, "verify_final_sc.py")
        assert os.path.isfile(verify_sc), "T54 missing scripts/verify_final_sc.py"
        ws54 = os.path.join(tmp, "ws54_v6")
        os.makedirs(os.path.join(ws54, "specs"), exist_ok=True)
        os.makedirs(os.path.join(ws54, "promoted_steps"), exist_ok=True)

        p54_gen = subprocess.run([
            occt_py44, "-c",
            f"import os\n"
            f"from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder\n"
            f"from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut\n"
            f"from OCP.gp import gp_Pnt, gp_Ax2, gp_Dir\n"
            f"from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs\n"
            f"out_dir = {os.path.join(ws54, 'promoted_steps')!r}\n"
            f"def save(sh, fn):\n"
            f"    w = STEPControl_Writer()\n"
            f"    w.Transfer(sh, STEPControl_AsIs)\n"
            f"    assert w.Write(os.path.join(out_dir, fn)) == 1\n"
            f"# Host hollow shell (40x40x20) with 20x20 top hatch opening through top 8mm wall\n"
            f"outer = BRepPrimAPI_MakeBox(gp_Pnt(0,0,0), gp_Pnt(40,40,20)).Shape()\n"
            f"cavity = BRepPrimAPI_MakeBox(gp_Pnt(4,4,4), gp_Pnt(36,36,12)).Shape()\n"
            f"solid_host = BRepAlgoAPI_Cut(outer, cavity).Shape()\n"
            f"save(solid_host, 'Host_Closed.step')\n"
            f"chimney = BRepPrimAPI_MakeBox(gp_Pnt(10,10,11), gp_Pnt(30,30,22)).Shape()\n"
            f"open_host = BRepAlgoAPI_Cut(solid_host, chimney).Shape()\n"
            f"save(open_host, 'Host_Open.step')\n"
            f"# Bridge block sitting beside host (X=50..70, Y=0..40, Z=0..10)\n"
            f"save(BRepPrimAPI_MakeBox(gp_Pnt(50,0,0), gp_Pnt(70,40,10)).Shape(), 'Bridge_Block.step')\n"
            f"# Tube/bar (X=0..30, Y=-2..2, Z=-2..2) placed via column-major transform!\n"
            f"save(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0,0,0), gp_Dir(1,0,0)), 2.5, 30.0).Shape(), 'Carbon_Tube.step')\n"
            f"# M3 screw (head/shank 10mm along +Z starting at Z=0)\n"
            f"save(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0,0,0), gp_Dir(0,0,1)), 1.5, 10.0).Shape(), 'DIN912_M3_Screw.step')\n"
            f"print('T54_STEPS_OK')\n"
        ], capture_output=True, text=True)
        assert p54_gen.returncode == 0 and "T54_STEPS_OK" in p54_gen.stdout, f"T54 STEP gen failed: {p54_gen.stdout} {p54_gen.stderr}"

        def _col_tr(tx, ty, tz):
            return [
                [1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
                [float(tx), float(ty), float(tz), 1.0],
            ]

        def _make_sc(sc_path, items):
            doc = {"format": "solidcraft/93", "units": "mm", "components": [], "occurrences": [], "features": [], "links": {}}
            with zipfile.ZipFile(sc_path, "w") as zf:
                for idx, (occ_name, step_fn, tr_mat, override_bytes) in enumerate(items, start=1):
                    cid = idx * 10
                    oid = cid + 1
                    fid = cid + 2
                    sp = os.path.join(ws54, "promoted_steps", step_fn)
                    raw = override_bytes if override_bytes is not None else open(sp, "rb").read()
                    sha = hashlib.sha256(raw).hexdigest()
                    blob = f"blobs/{sha}.step"
                    if blob not in zf.namelist():
                        zf.writestr(blob, raw)
                    doc["components"].append({"id": cid, "name": occ_name, "parent": 0})
                    doc["occurrences"].append({"id": oid, "name": f"{occ_name}:1", "component": cid, "parent": 0, "grounded": False, "transform": tr_mat})
                    doc["features"].append({"id": fid, "name": occ_name, "type": "import", "component": cid, "made_component": cid, "file": step_fn, "step": "", "step_blob": blob, "suppressed": False})
                zf.writestr("document.json", json.dumps(doc))

        hatch54_path = os.path.join(ws54, "specs", "hatch_access_checks.json")
        with open(hatch54_path, "w", encoding="utf-8") as fp:
            json.dump({"hatch_access_checks": [{
                "name": "top_service_hatch",
                "host_match": "Host_",
                "origin": [20.0, 20.0, 22.0],
                "dir": [0.0, 0.0, -1.0],
                "ray_length_mm": 12.0,
                "grid_offsets": [[0.0, 0.0], [3.0, 0.0], [-3.0, 0.0]],
                "max_solid_thickness_mm": 0.5,
            }]}, fp)

        # T54a: clean .sc (no clash + screw seated on Bridge top Z=10 + open hatch cavity) -> EXIT 0 PASS
        sc54a = os.path.join(ws54, "clean_final.sc")
        _make_sc(sc54a, [
            ("Host_Open", "Host_Open.step", _col_tr(0, 0, 0), None),
            ("Bridge_Block", "Bridge_Block.step", _col_tr(0, 0, 0), None),
            ("DIN912_M3_Screw_A", "DIN912_M3_Screw.step", _col_tr(60.0, 20.0, 10.0), None),
        ])
        rep54a = os.path.join(ws54, "rep54a.json")
        p54a = subprocess.run([occt_py44, verify_sc, sc54a, "--project-dir", ws54, "--expected-steps-dir", os.path.join(ws54, "promoted_steps"), "--out", rep54a], capture_output=True, text=True)
        assert p54a.returncode == 0, f"T54a expected PASS (rc=0): rc={p54a.returncode} {p54a.stdout} {p54a.stderr}"
        r54a = json.load(open(rep54a, encoding="utf-8"))
        assert r54a["verdict"] == "PASS" and r54a["checks"]["hatch_access"]["details"][0]["max_thickness_mm"] <= 0.5, f"T54a bad report: {r54a}"

        # T54b: tube colliding into Bridge_Block via column-major transform -> SC_REAL_CLASH (EXIT 2)
        sc54b = os.path.join(ws54, "clash_final.sc")
        _make_sc(sc54b, [
            ("Host_Open", "Host_Open.step", _col_tr(0, 0, 0), None),
            ("Bridge_Block", "Bridge_Block.step", _col_tr(0, 0, 0), None),
            ("Carbon_Tube", "Carbon_Tube.step", _col_tr(45.0, 20.0, 5.0), None),
        ])
        rep54b = os.path.join(ws54, "rep54b.json")
        p54b = subprocess.run([occt_py44, verify_sc, sc54b, "--project-dir", ws54, "--out", rep54b], capture_output=True, text=True)
        assert p54b.returncode == 2 and "SC_REAL_CLASH" in p54b.stdout, f"T54b expected SC_REAL_CLASH rc=2: rc={p54b.returncode} {p54b.stdout} {p54b.stderr}"

        # T54c: floating screw > 0.35 mm away -> SC_FLOATING_COMPONENT (EXIT 2)
        sc54c = os.path.join(ws54, "float_final.sc")
        _make_sc(sc54c, [
            ("Host_Open", "Host_Open.step", _col_tr(0, 0, 0), None),
            ("Bridge_Block", "Bridge_Block.step", _col_tr(0, 0, 0), None),
            ("DIN912_M3_Screw_Float", "DIN912_M3_Screw.step", _col_tr(60.0, 20.0, 14.0), None),
        ])
        rep54c = os.path.join(ws54, "rep54c.json")
        p54c = subprocess.run([occt_py44, verify_sc, sc54c, "--project-dir", ws54, "--out", rep54c], capture_output=True, text=True)
        assert p54c.returncode == 2 and "SC_FLOATING_COMPONENT" in p54c.stdout, f"T54c expected SC_FLOATING_COMPONENT rc=2: rc={p54c.returncode} {p54c.stdout} {p54c.stderr}"

        # T54d: solid 8 mm wall under hidden hatch -> HATCH_NO_OPENING_SOLID_WALL (EXIT 2)
        sc54d = os.path.join(ws54, "solid_hatch.sc")
        _make_sc(sc54d, [
            ("Host_Closed", "Host_Closed.step", _col_tr(0, 0, 0), None),
            ("Bridge_Block", "Bridge_Block.step", _col_tr(0, 0, 0), None),
        ])
        rep54d = os.path.join(ws54, "rep54d.json")
        p54d = subprocess.run([occt_py44, verify_sc, sc54d, "--project-dir", ws54, "--out", rep54d], capture_output=True, text=True)
        assert p54d.returncode == 2 and "HATCH_NO_OPENING_SOLID_WALL" in p54d.stdout, f"T54d expected HATCH_NO_OPENING_SOLID_WALL rc=2: rc={p54d.returncode} {p54d.stdout} {p54d.stderr}"
        r54d = json.load(open(rep54d, encoding="utf-8"))
        assert r54d["checks"]["hatch_access"]["details"][0]["max_thickness_mm"] >= 7.5, f"T54d expected ~8mm solid wall: {r54d['checks']['hatch_access']}"

        # Also check run_cad_gates.py --final-sc blocks on clash SC
        with open(os.path.join(ws54, "print_manufacturing_plan.json"), "w", encoding="utf-8") as fp:
            json.dump({"parts": [{"part_id": "Bridge_Block", "step_file": "promoted_steps/Bridge_Block.step", "process": "SLA", "build_axis": "+Z", "supports_policy": "ZERO_SUPPORT"}]}, fp)
        env54 = os.environ.copy()
        env54["CAD_OCCT_PYTHON"] = occt_py44
        p54g = subprocess.run([sys.executable, gates_sc, "--project", ws54, "--final-sc", sc54b, "--skip-cots", "--no-cache"], capture_output=True, text=True, env=env54)
        assert p54g.returncode == 2 and "SC_REAL_CLASH" in p54g.stdout, f"T54 run_cad_gates --final-sc failed to block clash: rc={p54g.returncode} {p54g.stdout} {p54g.stderr}"

        # Genericness leak check across v6.0.0 touched files
        for rel54 in ("scripts/verify_final_sc.py", "scripts/run_cad_gates.py", "hooks/cad_workflow_guard.py", "rules/AGENTS.md", "skills/cad-engineering-pipeline/SKILL.md"):
            txt54 = open(os.path.join(plugin_root, rel54), encoding="utf-8").read()
            hits54 = [tok for tok in leak_tokens if tok in txt54]
            assert not hits54, f"T54 project leak {hits54} in {rel54}"

        print("[PASS] T54 v6.0.0 verify_final_sc.py (PASS / SC_REAL_CLASH / SC_FLOATING_COMPONENT / HATCH_NO_OPENING_SOLID_WALL / --final-sc) OK")

        # =====================================================================
        # T55: v6.0.0 SCRATCH_PATH_IN_FUNCTIONAL_SPEC VETO + json.dumps() non-blocked
        # =====================================================================
        ws55 = os.path.join(tmp, "ws55_v6")
        os.makedirs(os.path.join(ws55, "specs"), exist_ok=True)
        shutil.copy2(os.path.join(ws54, "promoted_steps", "Bridge_Block.step"), os.path.join(ws55, "Bridge_Block.step"))
        with open(os.path.join(ws55, "print_manufacturing_plan.json"), "w", encoding="utf-8") as fp:
            json.dump({"parts": [{"part_id": "Bridge_Block", "step_file": "Bridge_Block.step", "process": "SLA", "build_axis": "+Z", "supports_policy": "ZERO_SUPPORT"}]}, fp)
        with open(os.path.join(ws55, "specs", "functional_checks.json"), "w", encoding="utf-8") as fp:
            json.dump({"checks": [{"name": "stale_clamp", "clamp_step": "/home/user/.gemini/brain/abc-123/scratch/old_clamp.step"}]}, fp)

        # T55a: run_cad_gates.py & verify_final_sc.py both HARD VETO /brain/.../scratch/...
        p55a = subprocess.run([sys.executable, gates_sc, "--project", ws55, "--skip-cots", "--no-cache"], capture_output=True, text=True, env=env54)
        assert p55a.returncode == 2 and "SCRATCH_PATH_IN_FUNCTIONAL_SPEC" in p55a.stdout, f"T55a expected SCRATCH_PATH_IN_FUNCTIONAL_SPEC VETO: rc={p55a.returncode} {p55a.stdout} {p55a.stderr}"
        p55a_sc = subprocess.run([occt_py44, verify_sc, sc54a, "--project-dir", ws55], capture_output=True, text=True)
        assert p55a_sc.returncode == 2 and "SCRATCH_PATH_FORBIDDEN" in p55a_sc.stdout, f"T55a verify_final_sc expected SCRATCH_PATH_FORBIDDEN VETO: rc={p55a_sc.returncode} {p55a_sc.stdout}"

        # T55b: read-only python using json.dumps(...) with print_manufacturing_plan.json -> MUST BE ALLOWED
        pd55 = os.path.join(tmp, "pd55")
        os.makedirs(pd55, exist_ok=True)
        out55b, _ = run_hook({
            "hookEventName": "PreToolUse",
            "conversationId": "conv_t55b",
            "workspaceRoots": [ws55],
            "toolCall": {
                "id": "t55b",
                "name": "run_command",
                "args": {
                    "CommandLine": "python3 -c \"import json; d=json.load(open('print_manufacturing_plan.json')); print(json.dumps(d))\" # allow_floating_islands"
                },
            },
        }, pd55)
        assert out55b.get("decision") == "allow", f"T55b read-only json.dumps() wrongly blocked: {out55b}"
        out55b_tamper, _ = run_hook({
            "hookEventName": "PreToolUse",
            "conversationId": "conv_t55b",
            "workspaceRoots": [ws55],
            "toolCall": {
                "id": "t55b_w",
                "name": "run_command",
                "args": {
                    "CommandLine": "python3 -c \"import json; json.dump({'x':1}, open('.cad_gates_certified.json','w'))\""
                },
            },
        }, pd55)
        assert out55b_tamper.get("decision") == "deny", f"T55b real json.dump() tamper must still be denied: {out55b_tamper}"

        print("[PASS] T55 v6.0.0 SCRATCH_PATH_IN_FUNCTIONAL_SPEC VETO + json.dumps() read-only unblocked (json.dump() still blocked) OK")

        print("\n=== ALL 55/55 ADVERSARIAL, ROUTING, ANTI-HANG, CHECKPOINT, ZERO-FREECAD, SMART-ZONE, ANTI-OOM, V4.1 ANTI-CHEAT, V4.2 ETA/RELAY, V4.3 FINISH/RAZOR, V4.4 ZERO-LEGACY, V5.0 SPEC/CR, V5.0.2 CAPTIVE-NUT/HW-LIB, V5.0.3 SUBASSEMBLY-GUARD, V5.0.4 SUPPORTED-ISLANDS, V5.0.5 FUNCTIONAL-CONTRACTS, V5.0.6 HEDGE-WAIVER/PERF, V5.0.7 FLAT-CLUSTER/CR-HARDENING, V5.0.8 LEDGER-NULL/VOL-EPS & V6.0.0 FINAL-SC/ANTI-BLINDNESS TESTS PASSED ===")


if __name__ == "__main__":
    main()
