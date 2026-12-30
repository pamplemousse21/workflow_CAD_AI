#!/usr/bin/env python3
"""
Automated unit & adversarial test suite for `hooks/cad_workflow_guard.py` (v3.1.0).
Verifies all 12 real-world & anti-cheating scenarios against the exact Antigravity
protojson stdin/stdout contract.
"""

import hashlib
import json
import os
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


def run_hook(payload, plugin_data):
    env = dict(os.environ)
    env["PLUGIN_DATA"] = plugin_data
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
        assert out_ro == {"decision": "allow"} and out_wr.get("decision") == "deny", f"T14 failed: {out_ro} / {out_wr}"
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
        assert out_py_docopen == {"decision": "allow"}, f"T15a false positive on doc.open/open(): {out_py_docopen}"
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
        print("[PASS] T17 Subagent anti-tunnel isolation & parent CB deduplication OK (17/17)")

        print("\n=== ALL 17/17 ADVERSARIAL & LIFECYCLE TESTS PASSED ===")


if __name__ == "__main__":
    main()
