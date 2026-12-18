"""Stage E2: what the user's request names that no step carries (re-split once, shown with the plan), and the Tester for a step with no proof."""
from harness import plan
from harness.messages import Message
from harness.plan import MAX_PROVEN_STEP_CHARS, MAX_STEP_CHARS, missing, proof_text, step_blocks
from harness.providers.fake import ScriptedProvider, text
from tests.test_plan import make_session
from tests.test_proof_flow import (  # noqa: F401 (keep_scale: an autouse fixture)
    ANSWER2,
    Rec,
    keep_scale,
    load_eval,
)
from tests.test_specialists import HELLO, V1, block, run, specialists

REQUEST = load_eval().REQUEST
FORMATS = ('objects "<type> <size>\\0<content>", trees "100644 <name>\\0<20 raw sha bytes>", "tree <sha>", "parent <sha>", "author", "committer", '
           '"ref: refs/heads/main"')
COMMANDS = ["init", "hash-object -w file.txt", "add a.txt b.txt", "commit -m first", "log", "branch dev", "checkout dev", "push remote", "serve {port}"]


def split_of(commands, formats=FORMATS):
    """The split's lines: one per command, the first also carrying the formats."""
    return "\n".join(f"minigit.py | {'add ' + formats if i == 0 else 'add'} {c.split()[0]} | python minigit.py {c} | prints ok".replace("prints ok", "page shows ok" if "{port}" in c else "prints ok")
                     for i, c in enumerate(commands))


GOOD = split_of(COMMANDS)
NO_PUSH = split_of([c for c in COMMANDS if not c.startswith("push")], formats="")        # no push, and none of the formats


# --- missing --------------------------------------------------------------------------------------------------------------------------

def test_a_full_split_misses_nothing_and_one_without_push_and_the_formats_misses_them():
    assert missing(REQUEST, GOOD) == []
    found = missing(REQUEST, NO_PUSH)
    assert any("100644" in m for m in found) and "python minigit.py push" in found and "python minigit.py init" not in found
    assert found.index("python minigit.py push") > [i for i, m in enumerate(found) if "100644" in m][0]       # in the order of the request


def test_python3_and_spacing_and_case_are_ignored_and_a_description_column_is_cut_off():
    assert missing("python3 app.py  login   log in the user", "File: app.py\nProve it with: python  app.py LOGIN ann") == []
    assert missing("python app.py login   log in", "python app.py logout") == ["python app.py login"]


def test_a_quote_is_compared_by_its_letters_and_digits_and_short_ones_and_other_lines_are_not_items():
    assert missing('Files hold "ref: refs/heads/main".', "HEAD holds ref refs heads main") == []
    assert missing('The `tree <sha>` line, an "id", and plain words.', "nothing") == ["tree <sha>"]


def test_at_most_twelve_items_without_duplicates():
    lines = "\n".join(f"python app.py cmd{i}" for i in range(20)) + "\npython app.py cmd0"
    found = missing(lines, "")
    assert len(found) == 12 and found == [f"python app.py cmd{i}" for i in range(12)]


def test_a_split_step_may_be_1600_characters_and_an_unsplit_one_is_still_cut_at_900():
    add = "word " * 300
    assert 900 < len(proof_text("a.py", add, "python a.py x", "prints y")) <= MAX_PROVEN_STEP_CHARS == 1_600
    assert "python a.py x" in proof_text("a.py", add, "python a.py x", "prints y") and "Expect: prints y" in proof_text("a.py", add, "python a.py x", "prints y")
    assert all(len(b) <= MAX_STEP_CHARS == 900 for b in step_blocks("1. a.py: x\n" + "   detail " * 300 + "\n2. b.py: y"))
    assert len(step_blocks("1. a.py: x\n" + "   detail " * 300 + "\n2. b.py: y")[0]) == 900


# --- the re-split -----------------------------------------------------------------------------------------------------------------------

def session(tmp_path, monkeypatch, replies, **settings):
    s = make_session(tmp_path, monkeypatch, mode="plan", ui=Rec(), **settings)
    s.agent.messages.append(Message.user(REQUEST, checkpoint="c"))
    s.agent.provider = ScriptedProvider([text(r) for r in replies])
    return s


def test_a_split_that_misses_things_is_asked_again_with_them_named_and_the_better_one_is_taken(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, [NO_PUSH, GOOD])
    found = s.split_plan(ANSWER2)
    again = s.agent.provider.requests[1][0][1].content
    assert len(s.agent.provider.requests) == 2 and again.startswith(plan.SPLIT_REQUEST.split("{request}")[0]) and "python minigit.py push" in again and "100644" in again
    assert len(found) == 9 and s.plan_missing == []


def test_the_first_split_is_kept_when_the_second_misses_more_or_is_not_accepted_or_the_model_fails(tmp_path, monkeypatch):
    worse = split_of(COMMANDS[:3], formats="")
    for second in ([worse], ["not steps"], []):                                     # [] : the scripted model has no reply left, which is a ProviderError
        s = session(tmp_path, monkeypatch, [NO_PUSH, *second])
        found = s.split_plan(ANSWER2)
        assert len(found) == 8 and "python minigit.py push" in s.plan_missing and len(s.agent.provider.requests) == 2


def test_a_second_split_that_misses_the_same_number_is_not_taken_and_a_complete_first_one_is_not_asked_twice(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, [NO_PUSH, NO_PUSH.replace("hash-object", "hash-object")])
    assert len(s.split_plan(ANSWER2)) == 8 and len(s.agent.provider.requests) == 2
    s = session(tmp_path / "b", monkeypatch, [GOOD])
    assert len(s.split_plan(ANSWER2)) == 9 and len(s.agent.provider.requests) == 1


def test_what_is_still_missing_is_shown_with_the_plan_before_the_question(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch, [NO_PUSH, NO_PUSH])
    s.ui.answers, s.agent.stop_reason = ["k"], "completed"
    s.after_plan(ANSWER2)
    shown = s.ui.plans[0]
    assert "From your request, in no step:" in shown and "python minigit.py push" in shown and shown.index("From your request") < len(shown)
    s = session(tmp_path / "b", monkeypatch, [GOOD])
    s.ui.answers, s.agent.stop_reason = ["k"], "completed"
    s.after_plan(ANSWER2)
    assert "From your request" not in s.ui.plans[0]


def test_the_splits_prompt_asks_for_the_requests_own_words_in_each_step():
    assert "exactly as the request writes them" in plan.SPLIT_REQUEST and "sees only its own step" in plan.SPLIT_REQUEST


# --- the Tester -------------------------------------------------------------------------------------------------------------------------

NO_PROOF = "minigit.py | add init | python minigit.py init | creates .minigit/HEAD\nminigit.py | add hello | python minigit.py hello | nothing to check"
GOOD_PROOF = "python minigit.py hello | prints hello world"


def prover_calls(s):
    return [m for m, _ in s.agent.provider.requests if m[0].content.startswith("You prove")]


def prover_session(tmp_path, monkeypatch, replies, split=NO_PROOF, **settings):
    s = make_session(tmp_path, monkeypatch, mode="plan", ui=Rec(), **({"specialists": True} | settings))
    s.agent.messages.append(Message.user("a request that must never reach the Tester", checkpoint="c"))
    s.agent.provider = ScriptedProvider([text(r) for r in [split, *replies]])
    return s


def test_a_step_with_no_proof_gets_the_testers_proof_and_it_is_shown_approved_and_run_without_asking(tmp_path, monkeypatch):
    s = specialists(tmp_path, monkeypatch, [], split=NO_PROOF)
    s.agent.provider.replies += [text(GOOD_PROOF), block(V1), block(HELLO), text("All checked.")]
    # the order the model is asked in: plan answer, split, Tester, Builder, Builder, last check
    run(s)
    assert "python minigit.py hello" in s.ui.plans[0] and "expect: prints hello world" in s.ui.plans[0]
    assert [v for _, v in s.ui.proofs()][:2] == ["proved", "proved"] and s.plan_size == 0
    assert len(prover_calls(s)) == 1 and ("tester", 2, 1, "ok") in [e[1] for e in s.ui.events if e[0] == "specialist"]


def test_the_tester_sees_only_the_step(tmp_path, monkeypatch):
    s = prover_session(tmp_path, monkeypatch, [GOOD_PROOF])
    found = s.split_plan(ANSWER2)
    (messages,) = prover_calls(s)
    assert [m.role for m in messages] == ["system", "user"] and messages[1].content == plan.proven_steps(NO_PROOF)[1][1]      # the step as the split made it
    assert "must never reach" not in messages[1].content and "init" not in messages[1].content and found[1][1].endswith("Expect: prints hello world")
    assert "Prove it with: python minigit.py hello\n" in found[1][1]


def test_a_bad_reply_goes_back_and_after_four_calls_the_step_stays_as_it_was(tmp_path, monkeypatch):
    s = prover_session(tmp_path, monkeypatch, ["I think it works.", "python minigit.py hello | prints", "python other.py hello | prints x", "rm -rf x | prints y"])
    found = s.split_plan(ANSWER2)
    assert len(prover_calls(s)) == 4 and s.agent.provider.replies == []
    assert found[1][1] == plan.proven_steps(NO_PROOF)[1][1] and "Expect" not in found[1][1]
    sent_back = [m.content for m in prover_calls(s)[3] if m.role == "user"][-1]
    assert sent_back and "python" in sent_back


def test_a_good_second_reply_is_taken(tmp_path, monkeypatch):
    s = prover_session(tmp_path, monkeypatch, ["no idea", "Sure:\n" + GOOD_PROOF])
    assert s.split_plan(ANSWER2)[1][1].endswith("Expect: prints hello world") and len(prover_calls(s)) == 2


def test_with_the_setting_off_no_tester_runs(tmp_path, monkeypatch):
    s = prover_session(tmp_path, monkeypatch, [GOOD_PROOF], specialists=False)
    assert s.split_plan(ANSWER2) == plan.proven_steps(NO_PROOF) and len(s.agent.provider.requests) == 1


def test_a_step_with_a_good_proof_and_a_step_that_is_not_python_get_no_tester(tmp_path, monkeypatch):
    s = prover_session(tmp_path, monkeypatch, [], split="minigit.py | add init | python minigit.py init | creates .minigit/HEAD\nnotes.txt | write notes | python notes.txt | prints x")
    assert len(s.split_plan(ANSWER2)) == 2 and len(s.agent.provider.requests) == 1


def test_a_limit_in_the_tester_leaves_the_rest_as_it_is_and_warns(tmp_path, monkeypatch):
    s = prover_session(tmp_path, monkeypatch, [GOOD_PROOF])
    monkeypatch.setattr(type(s), "limit_reason", lambda self: "too many calls")
    found = s.split_plan(ANSWER2)
    assert found == plan.proven_steps(NO_PROOF) and any("too many calls" in w for w in s.ui.warnings) and prover_calls(s) == []
