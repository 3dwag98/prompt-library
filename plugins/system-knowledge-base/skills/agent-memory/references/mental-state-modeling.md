# Modelling beliefs, desires and intentions

Use this when you must explain why an agent acted, audit its reasoning, or
coordinate agents that negotiate goals. For ordinary task agents, a plan
file and a fact store are enough.

## The three kinds

| Kind | Meaning | Example |
|---|---|---|
| Belief | What the agent holds true, with evidence and confidence | "The refund limit is 1000 (user, 2026-12-16; app/main.py:5)" |
| Desire | A goal it could pursue, with a priority | "Keep the tests green (priority high)" |
| Intention | A goal it committed to, with a plan and the beliefs that justify it | "Change the constant in app/main.py, because belief B12 and constraint C3" |

Store them as facts with `kind` set (`memory_store.py add --kind belief`
...). Use the subject for the agent (or the agent and topic), the predicate
for the proposition, and record justifications as tags or as separate
facts (`subject: intention-I4, predicate: justified-by, value: B12`).

## Update rules

1. **New evidence updates beliefs** by supersession (the old belief closes
   with the date the new one starts).
2. **When a belief closes, review the intentions that cite it.** Keep,
   revise or drop each, and record which and why.
3. **Desires become intentions by commitment**: a decision with a reason.
   Record the decision; do not let intentions appear without one.
4. **Intentions end** by success, failure (with the reason) or being
   superseded by another intention.

## From external data to beliefs and back

* Turn retrieved records or graph triples into beliefs with their source
  attached; never adopt them without provenance.
* When the agent acts, write the outcome back as new beliefs (the world
  after the action), so the next deliberation starts from the current state.

## Explaining an action

An explanation is the chain: action -> intention -> justifying beliefs
(with evidence) and desires (with priority). If any link is missing, the
action was not justified by the model, and that is itself a finding.

## Keep it small

Model only the mental states that decisions depend on. A dozen beliefs and
a few intentions per task are typical; hundreds mean you are modelling the
world, which belongs in the knowledge base, not in the agent's mind.

## Competency questions to test the model

* Which intentions are active, and which beliefs justify each?
* Which intentions depend on a belief that changed today?
* What did the agent believe when it took action X?
* Which desires were never adopted, and why?
