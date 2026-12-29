"""Guardrails around the chat assistant, run by NVIDIA NeMo Guardrails.

    message --[input rails]--> agent --answer--> [output rails] --> shown to the user

NeMo is used in check mode: the assistant keeps its own agent loop and asks NeMo for a
verdict twice, on the person's message and on the finished answer. Which rails run, and in
what order, is the policy in `config/config.yml`. Each rail is a short flow in
`config/rails.co` that calls one check from `actions.py`.

    rules.py      checks that need no model: patterns and word lists
    grounding.py  is every fact about the person in the answer backed by what was looked up?
    actions.py    the checks as NeMo actions
    engine.py     builds NeMo once, runs a check, and turns the result into a Verdict
    replies.py    the fixed replies, and what the model is told when it must write again

Three things are done where the text enters the app, not in a NeMo rail:

- Personal data is masked in the API route, because the message is stored there.
- Tool results are cleaned of instructions where tools return (`chat/scope.py`). NeMo's own
  tool rails need its other engine, which cannot run this app's checks.
- The emergency screen (`chat/safety.py`) runs before everything else.

This file imports nothing, so that loading the chat does not load NeMo. `engine.py` loads
it when the first message is checked.
"""
