"""Hermes Agent support in plugin/ai_alert.py. Run with `python3 -m unittest discover tests`."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "plugin"))

import ai_alert  # noqa: E402


def located(cwd="/home/me/code/zehll", pid=42):
    return lambda sid: (cwd, pid)


def fire(sessions, event, sid="s1", locate=located(), **extra):
    ai_alert.hermes_update(sessions, sid, event, {"platform": "cli", **extra}, locate)
    return sessions


class HermesStates(unittest.TestCase):
    def test_session_open_creates_an_idle_session(self):
        sessions = fire({}, "on_session_open")
        s = sessions["s1"]
        self.assertEqual((s["agent"], s["state"], s["cwd"], s["pid"]), ("hermes", "idle", "zehll", 42))

    def test_turn_lifecycle_maps_to_states(self):
        sessions = fire({}, "on_session_open")
        for event, state in [
            ("pre_llm_call", "working"),
            ("on_human_input_request", "attention"),
            ("post_tool_call", "working"),
            ("on_session_end", "waiting"),
        ]:
            fire(sessions, event)
            self.assertEqual(sessions["s1"]["state"], state, event)

    def test_first_prompt_creates_a_session_opened_before_the_hooks(self):
        self.assertEqual(fire({}, "pre_llm_call")["s1"]["state"], "working")

    def test_tool_calls_never_create_sessions(self):
        self.assertEqual(fire({}, "post_tool_call"), {})
        self.assertEqual(fire({}, "on_session_end"), {})

    def test_subagents_and_messaging_chats_are_not_shown(self):
        self.assertEqual(fire({}, "pre_llm_call", parent_session_id="parent"), {})
        self.assertEqual(fire({}, "pre_llm_call", platform="telegram"), {})

    def test_finalize_removes_the_session(self):
        sessions = fire({}, "on_session_open")
        self.assertEqual(fire(sessions, "on_session_finalize"), {})

    def test_compaction_moves_the_session_to_its_new_id(self):
        sessions = fire({}, "on_session_open", sid="old")
        started = sessions["old"]["ts"]
        fire(sessions, "post_compaction", sid="new", old_session_id="old")
        self.assertEqual(list(sessions), ["new"])
        self.assertEqual((sessions["new"]["id"], sessions["new"]["ts"]), ("new", started))

    def test_new_session_in_the_same_client_replaces_the_old_one(self):
        sessions = fire({}, "on_session_open", sid="a")
        fire(sessions, "on_session_open", sid="b")
        self.assertEqual(list(sessions), ["b"])

    def test_unknown_cwd_still_shows_the_session(self):
        sessions = fire({}, "on_session_open", locate=lambda sid: ("", None))
        self.assertEqual((sessions["s1"]["cwd"], sessions["s1"]["pid"]), ("", None))


class PickClient(unittest.TestCase):
    clients = [(10, "/p/a", 100), (11, "/p/b", 200), (12, "/p/a", 300)]

    def test_newest_client_in_the_session_cwd(self):
        self.assertEqual(ai_alert.pick_client(self.clients, "/p/a", set()), 12)

    def test_skips_clients_other_sessions_own(self):
        self.assertEqual(ai_alert.pick_client(self.clients, "/p/a", {12}), 10)

    def test_none_without_a_match(self):
        self.assertIsNone(ai_alert.pick_client(self.clients, "/p/c", set()))
        self.assertIsNone(ai_alert.pick_client(self.clients, "", set()))


if __name__ == "__main__":
    unittest.main()
