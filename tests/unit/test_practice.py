"""The practice agent, played by a stand-in model: the right steps earn the reward, nonsense does not end the episode early."""

import json

from dupe.envs.tasks_medusa import get_task
from dupe.practice.agent import action_of, make_env, run_episode
from dupe.practice.split import TEST_KINDS, kind, practice_tasks, test_tasks


def scripted(task_id):
    steps = [json.dumps({"method": a.method, "path": a.path, "body": a.body, "bind": a.bind}) for a in get_task(task_id).solution]
    replies = iter([f"Sure.\n```json\n{s}\n```" for s in steps] + ['<think>all good</think>{"done": true}'])
    return lambda messages: next(replies)


def test_the_right_steps_pass_on_the_dupe_and_answers_are_short():
    ep = run_episode(make_env("refund_damaged_item", "dupe"), scripted("refund_damaged_item"), seed=3)
    assert ep.reward == 1.0 and ep.finished and ep.bad_replies == 0
    assert all(len(m["content"]) <= 2_500 for m in ep.messages if m["role"] == "user")


def test_a_model_that_only_chats_runs_out_of_steps():
    ep = run_episode(make_env("refund_damaged_item", "dupe", max_steps=4), lambda messages: "I would capture the payment.")
    assert (ep.reward, ep.steps, ep.bad_replies, ep.finished) == (0.0, 4, 4, False)


def test_the_hand_written_copy_rewards_a_wrong_solution_the_dupe_refuses():
    trap = get_task("cancel_paid_order")
    replies = [json.dumps({"method": a.method, "path": a.path, "body": a.body}) for a in trap.solution] + ['{"done": true}']
    rewards = {b: run_episode(make_env("cancel_paid_order", b), lambda m, it=iter(list(replies)): next(it)).reward for b in ("dupe", "handwritten")}
    assert rewards["dupe"] == 1.0 and rewards["handwritten"] == 0.0


def test_practice_and_test_tasks_do_not_overlap():
    for split in ("within", "kinds"):
        p, t = set(practice_tasks(split)), set(test_tasks(split))
        assert not p & t and len(p) > 90 and len(t) > 50 and len(p | t) == 176
    kinds = {kind(x) for x in practice_tasks("within")}
    assert kinds == {kind(x) for x in test_tasks("within")} - {"core"}  # every kind is practised and tested
    assert all(kind(x) not in TEST_KINDS for x in practice_tasks("kinds"))
    assert action_of('x {"a": {"b": 1}} y') == '{"a": {"b": 1}}' and action_of("no json") is None


def test_strange_replies_cost_a_step_and_never_the_episode():
    odd = ['{"method": {"POST": "/admin/payments/{p1}/capture"}, "path": "/x"}', '{"method": "POST", "path": 7}',
           '{"method": "POST", "path": "/admin/payments/{p1}/refund", "body": "ten"}', '{"method": "GET", "path": "/admin/orders", "params": [1]}',
           '{"done": "yes"}', '{"method": ["POST"], "path": "/admin/orders"}']
    replies = iter(odd + ['{"done": true}'])
    ep = run_episode(make_env("refund_damaged_item", "dupe"), lambda messages: next(replies))
    assert (ep.steps, ep.reward, ep.finished) == (len(odd) + 1, 0.0, True)
    assert all("error" in m["content"] for m in ep.messages[3:-1:2])  # each strange reply was answered with an error


def test_a_broken_done_is_still_done_but_a_valid_action_wins():
    assert action_of('{"method": "done": true}') == '{"done": true}' and action_of('{"Done": TRUE}') == '{"done": true}'
    assert action_of('{"method": "GET", "path": "/admin/orders"} then {"done": true}') == '{"method": "GET", "path": "/admin/orders"}'
    assert action_of('{"method": "POST", "path": "/x", "body": {"done": "true"}') != '{"done": true}'  # broken, and it does not say done
