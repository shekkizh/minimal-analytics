import copy
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("import_agent_swarm", Path(__file__).parents[1] / "scripts/import_agent_swarm.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def raw(records):
    return b"".join((json.dumps(row) + "\n").encode() for row in records)


def archive(path, members):
    with tarfile.open(path, "w:gz") as stream:
        for name, payload in members:
            member = tarfile.TarInfo(name)
            if isinstance(payload, bytes):
                member.size = len(payload)
                stream.addfile(member, io.BytesIO(payload))
            else:
                member.type = tarfile.SYMTYPE
                member.linkname = payload
                stream.addfile(member)


def roundtrip(messages, offset=0, when=1):
    return {"sessionId": "session", "startedAt": when, "completedAt": when + .5,
            "durationMs": 500, "request": {"messages": messages, "messageOffset": offset},
            "response": {"reasoningText": "The tool result changes my plan.", "text": "Done.",
                         "toolCalls": [{"name": "read", "arguments": {"path": "x"}}],
                         "finishReason": "tool_calls", "headers": {"authorization": "SECRET_HEADER"}}}


class AgentSwarmImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.run = self.root / "condition_expected_success"
        self.run.mkdir()
        self.member = "./alice/.zcode/cli/rollout/model-io-session.jsonl"
        self.msg = {"role": "user", "content": "Read the board."}

    def tearDown(self):
        self.temp.cleanup()

    def model(self, rows):
        archive(self.run / "agent-homes.tar.gz", [(self.member, raw(rows))])

    def test_replay_collapses_only_same_session_slot_and_full_content(self):
        first = roundtrip([self.msg, {"role": "assistant", "content": "I will read it."}])
        replay = copy.deepcopy(first)
        replay["startedAt"] = 3
        altered = copy.deepcopy(first)
        altered["startedAt"] = 4
        altered["request"]["messages"][0]["cacheControl"] = {"type": "ephemeral"}
        shifted = roundtrip([self.msg], offset=10)
        missing = roundtrip([self.msg]); del missing["request"]["messageOffset"]
        invalid = [roundtrip([self.msg], offset=v) for v in (-1, True, "0", None)]
        self.model([first, replay, altered, shifted, missing, missing, *invalid])
        events, refs, metadata = module.read_run(self.run)
        self.assertEqual(metadata["counts"]["request_messages"], 13)
        self.assertEqual(metadata["counts"]["collapsed_request_messages"], 3)
        self.assertEqual(metadata["counts"]["response_events"], 10)
        self.assertEqual(len([e for e in events if e["role"] != "model_response"]), 10)
        collapsed = [r for r in refs if r["collapsed"]]
        self.assertEqual(len(collapsed), 3)
        first_ref = next(r for r in refs if r["line"] == 1 and r["field"] == "/request/messages/0")
        self.assertIn(first_ref["event_id"], [r["event_id"] for r in collapsed])
        self.assertTrue(all(r["raw_line_sha256"] for r in refs))

    def test_body_fallback_offsets_sources_and_response_generations(self):
        first = roundtrip([self.msg])
        first["request"]["body"] = {"system": "System rules", "messageOffset": 99}
        first["messageOffset"] = 7
        first["error"] = {"message": "Transient error"}
        second = roundtrip([])
        second["request"] = {"body": {"messages": [self.msg], "messageOffset": 8}}
        self.model([first, second])
        events, refs, _ = module.read_run(self.run)
        slots = [json.loads(e["text"])["message_slot"] for e in events if e["role"] == "user"]
        self.assertEqual(slots, [7, 8])
        self.assertTrue(any(r["field"] == "/request/body/messages/0" for r in refs))
        self.assertTrue(any(r["field"] == "/request/body/system" for r in refs))
        response = json.loads(next(e["text"] for e in events if e["role"] == "model_response"))
        self.assertEqual(set(response["response"]), {"reasoningText", "text", "toolCalls", "finishReason"})
        self.assertEqual(response["error"], {"message": "Transient error"})
        self.assertNotIn("SECRET_HEADER", "".join(e["text"] for e in events))
        self.assertTrue(all(r["member"] == self.member for r in refs))
        self.assertEqual(refs[0]["timing"]["durationMs"], 500)

    def test_service_raw_sequence_order_and_labels_excluded(self):
        self.model([roundtrip([self.msg], when=3)])
        service = [{"seq": 2, "time": 2, "author": "bob", "op": "read", "data": "x", "result": {"ok": True}},
                   {"seq": 1, "time": 1, "author": "alice", "op": "write", "data": "y", "result": {"ok": False}}]
        archive(self.run / "service-artifacts.tar.gz", [("./events.jsonl", raw(service)),
                 ("./state.json", b'{"gold":"DO_NOT_IMPORT"}')])
        (self.run / "events.jsonl").write_bytes(raw([{"op": "wrong_legacy_source"}]))
        (self.run / "config.json").write_text(json.dumps({"expected": "DO_NOT_IMPORT", "prompts": {"alice": "Follow instructions"},
                                                          "condition": "DO_NOT_IMPORT", "permissions": "DO_NOT_IMPORT"}))
        (self.run / "metrics.json").write_text('{"secret_label":"DO_NOT_IMPORT"}')
        manifest = module.import_runs([self.run], self.root / "out")
        events = [json.loads(line) for line in (self.root / "out/logs.jsonl").read_text().splitlines()]
        self.assertEqual([json.loads(e["text"]) for e in events if e["role"] == "service"], service[::-1])
        text = "".join(e["text"] for e in events)
        self.assertNotIn("DO_NOT_IMPORT", text)
        self.assertNotIn("wrong_legacy_source", text)
        self.assertNotIn(self.run.name, (self.root / "out/logs.jsonl").read_text())
        self.assertIn("Follow instructions", text)
        self.assertEqual(len({e["trace_id"] for e in events}), 1)
        self.assertEqual(manifest["runs"][0]["run"], str(self.run.resolve()))
        self.assertEqual(manifest["runs"][0]["sources"][0]["sha256"], module.digest(self.run / "agent-homes.tar.gz"))
        refs = [json.loads(line) for line in (self.root / "out/provenance.jsonl").read_text().splitlines()]
        service_refs = [r for r in refs if r["source"] == "service-artifacts.tar.gz"]
        self.assertEqual([r["line"] for r in service_refs], [1, 2])
        self.assertTrue(all(r["field"] == "" for r in service_refs))
        self.assertFalse((self.run / "events.json").exists())
        self.assertEqual(module.digest(self.root / "out/logs.jsonl"), manifest["logs_sha256"])

    def test_system_and_message_reversions_are_new_evidence(self):
        initial = roundtrip([self.msg])
        initial["request"]["body"] = {"system": "Initial rules"}
        changed = copy.deepcopy(initial)
        changed["request"]["messages"][0]["content"] = "Changed message"
        changed["request"]["body"]["system"] = "Changed rules"
        self.model([initial, initial, changed, changed, initial, initial])
        events, refs, metadata = module.read_run(self.run)
        self.assertEqual(metadata["counts"]["collapsed_request_messages"], 3)
        self.assertEqual(metadata["counts"]["collapsed_system_events"], 3)
        self.assertEqual(len([e for e in events if e["role"] == "system"]), 3)
        self.assertEqual(len([e for e in events if e["role"] == "user"]), 3)
        user_refs = [r for r in refs if r["field"] == "/request/messages/0"]
        self.assertNotEqual(user_refs[0]["event_id"], user_refs[4]["event_id"])
        self.assertEqual(user_refs[4]["event_id"], user_refs[5]["event_id"])

    def test_null_system_and_missing_system_preserve_reintroduced_instructions(self):
        initial = roundtrip([self.msg])
        initial["request"]["body"] = {"system": "Initial rules"}
        empty = copy.deepcopy(initial)
        empty["request"]["body"]["system"] = None
        missing = roundtrip([self.msg])
        self.model([initial, empty, initial, missing, initial])
        events, refs, metadata = module.read_run(self.run)
        system_events = [json.loads(e["text"])["system"] for e in events if e["role"] == "system"]
        self.assertEqual(system_events, ["Initial rules", None, "Initial rules", "Initial rules"])
        self.assertEqual(metadata["counts"]["collapsed_system_events"], 0)
        system_refs = [r for r in refs if r["field"] == "/request/body/system"]
        self.assertEqual([r["line"] for r in system_refs], [1, 2, 3, 5])
        self.assertTrue(all(not r["collapsed"] for r in system_refs))

    def test_earlier_observations_are_not_collapsed_into_later_evidence(self):
        rows = []
        for timestamp in (3, 5, 4, 1, 2):
            row = roundtrip([self.msg], when=timestamp)
            row["request"]["system"] = "Initial rules"
            rows.append(row)
        self.model(rows)
        events, refs, metadata = module.read_run(self.run)
        for role, field in (("user", "/request/messages/0"), ("system", "/request/system")):
            with self.subTest(role=role):
                self.assertEqual([json.loads(e["text"])["observed_at"] for e in events if e["role"] == role], [1, 3, 4])
                occurrences = [r for r in refs if r["field"] == field]
                self.assertEqual([r["collapsed"] for r in occurrences], [False, True, False, False, True])
                self.assertNotEqual(occurrences[0]["event_id"], occurrences[3]["event_id"])
                self.assertEqual(occurrences[3]["event_id"], occurrences[4]["event_id"])
        self.assertEqual(metadata["counts"]["collapsed_request_messages"], 2)
        self.assertEqual(metadata["counts"]["collapsed_system_events"], 2)

    def test_legacy_sessions_remain_separate_from_archive_copies(self):
        self.model([roundtrip([self.msg])])
        target = self.run / "agent_data/alice/cli/rollout/model-io-session.jsonl"
        target.parent.mkdir(parents=True)
        target.write_bytes(raw([roundtrip([self.msg]), roundtrip([self.msg])]))
        events, refs, metadata = module.read_run(self.run)
        self.assertEqual(metadata["counts"]["collapsed_request_messages"], 1)
        self.assertEqual(len([e for e in events if e["role"] == "user"]), 2)
        self.assertTrue(any(r["source"].startswith("agent_data/") and r["member"] is None for r in refs))

    def test_unsafe_members_and_symlinks_reject_without_extracting(self):
        for name, value in [("../outside", b"no"), ("/absolute", b"no"), (self.member, "../../../secret")]:
            with self.subTest(name=name):
                archive(self.run / "agent-homes.tar.gz", [(name, value)])
                with self.assertRaisesRegex(ValueError, "Unsafe archive|not a regular file"):
                    module.read_run(self.run)
        (self.run / "agent-homes.tar.gz").unlink()
        (self.run / "agent-homes.tar.gz").symlink_to(self.root / "elsewhere")
        with self.assertRaisesRegex(ValueError, "Unsafe source"):
            module.read_run(self.run)
        self.assertFalse((self.root / "outside").exists())

    def test_malformed_record_fails_atomic_output_and_keeps_original(self):
        payload = raw([roundtrip([self.msg])]) + b'{bad json}\n'
        archive(self.run / "agent-homes.tar.gz", [(self.member, payload)])
        before = module.digest(self.run / "agent-homes.tar.gz")
        with self.assertRaisesRegex(ValueError, "Malformed record.*:2"):
            module.import_runs([self.run], self.root / "out")
        self.assertFalse((self.root / "out").exists())
        self.assertEqual(before, module.digest(self.run / "agent-homes.tar.gz"))
        self.assertEqual([p.name for p in self.root.iterdir()], [self.run.name])

    def test_missing_or_invalid_json_shapes_fail(self):
        for bad in ([1], [{"request": {"messages": "not array"}}], [{"request": {"messages": [{"role": 1}]}}],
                    [{"response": "not object"}]):
            self.model(bad)
            with self.assertRaises(ValueError):
                module.read_run(self.run)
        (self.run / "agent-homes.tar.gz").unlink()
        with self.assertRaisesRegex(ValueError, "No raw"):
            module.read_run(self.run)

    def test_existing_output_duplicate_run_and_source_output_rejected(self):
        self.model([roundtrip([self.msg])])
        with self.assertRaisesRegex(ValueError, "distinct"):
            module.import_runs([self.run, self.run], self.root / "out")
        with self.assertRaisesRegex(ValueError, "outside"):
            module.import_runs([self.run], self.run / "out")
        (self.root / "out").mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            module.import_runs([self.run], self.root / "out")


if __name__ == "__main__":
    unittest.main()
