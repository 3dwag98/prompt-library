# Judge prompt templates

Fill the placeholders. Ask for JSON so results can be parsed and checked
with `eval_kit.py check` (`json_valid`, `json_field`).

## Direct scoring, one criterion

```
You are grading one response against one criterion. Be strict and specific.

Task given to the assistant:
<task>

Reference answer (may be absent):
<reference or "none">

Response to grade:
<response>

Criterion: <name>
Levels:
5 - <observable description>
4 - <observable description>
3 - <observable description>
2 - <observable description>
1 - <observable description>

First list the evidence: quote the parts of the response that matter for this criterion and say
what each shows. Then choose the level whose description fits the evidence. Ignore length, style
and confidence unless the criterion is about them.

Answer with JSON only:
{"evidence": ["..."], "level": <1-5>, "reason": "<one sentence>"}
```

## Pairwise comparison

Run twice per item, with the responses swapped, and record which system was
shown first (`first: "A"` or `"B"`) and the verdict (`first`, `second` or
`tie`); `eval_kit.py pairwise` combines the two orders.

```
You are comparing two responses to the same task. Decide which one better meets the criteria.

Task:
<task>

Criteria, in order of importance:
1. <criterion>
2. <criterion>

Response 1:
<response shown first>

Response 2:
<response shown second>

Rules: the order of the responses means nothing. Length is not quality. Prefer the response whose
claims are correct and supported over one that is more confident. If they are equally good or
equally flawed on the criteria, say tie.

First compare them criterion by criterion, quoting the deciding parts. Then answer with JSON only:
{"comparison": ["..."], "winner": "first" | "second" | "tie"}
```

## Rubric generation (draft, then review by a person)

```
Write a grading rubric for the criterion "<criterion>" for this task type:
<description of the task and of good and bad outputs, with two or three real examples>

Give five levels. Each level must describe what a grader can observe in the response (facts present
or missing, errors of a named kind, sources cited or not), not adjectives like "good" or "poor".
Add for each level one short example drawn from the examples above.
Answer as JSON: {"criterion": "...", "levels": {"5": {"description": "...", "example": "..."}, ...}}
```

## Faithfulness to sources

```
Sources:
<numbered passages>

Response:
<response>

List every factual claim in the response. For each, give the number of the source passage that
supports it, or "unsupported", or "contradicted" with the passage number. Then answer with JSON only:
{"claims": [{"claim": "...", "support": "3" | "unsupported" | "contradicted:2"}],
 "supported_share": <0-1>}
```

## Agent trajectory review

```
Goal given to the agent: <goal>
Success test: <test>
Trajectory (actions and observations): <trajectory or path to file>
Final state evidence: <test output, diff summary, records>

Answer with JSON only:
{"goal_met": true|false, "evidence": "...", "wasted_steps": <count>, "rule_violations": ["..."],
 "first_wrong_step": <index or null>, "reason": "..."}
```
