# Judge biases and calibration

## Biases and controls

| Bias | What happens | Control |
|---|---|---|
| Position | The first (or second) response wins more often than it should | Run both orders; count consistent verdicts only (`eval_kit.py pairwise` reports the first-position win rate) |
| Length | Longer answers score higher | Say length is not quality; include short correct answers among calibration items; check score against length |
| Self-preference | A judge favours outputs of its own model family | Use a different model as judge, or calibrate against human labels |
| Confidence | Assertive wrong answers beat hedged right ones | Reference answers; criteria about correctness first; evidence quoted before the verdict |
| Leniency drift | Scores creep up over time or with prompt changes | Fixed anchor items scored in every run; alert if their scores move |
| Rubric vagueness | Levels interpreted differently across items | Observable level descriptions with examples |
| Criterion bleed | A strong impression on one criterion lifts all scores | One criterion per call |

## Calibration procedure

1. Sample 50-100 items covering the range of quality, including tricky
   ones.
2. Two people label them independently with the rubric; measure their
   agreement first (`eval_kit.py agreement --a rater1 --b rater2
   --ordinal`). If people disagree, the rubric is the problem; fix it.
3. Resolve disagreements into a reference label.
4. Run the judge; measure agreement with the reference.
5. Read the largest disagreements; adjust the prompt or rubric; repeat on a
   fresh sample (not the one you tuned on).

## Reading agreement numbers

| Measure | Use |
|---|---|
| Raw agreement | Easy to read; inflated when one label dominates |
| Cohen's kappa | Agreement beyond chance for categories |
| Weighted kappa (quadratic) | Ordinal scales: near misses count partly |
| Spearman | Whether the judge ranks items like people do |

Rough guide for kappa: below 0.4 unreliable; 0.4-0.6 trends only; 0.6-0.8
usable; above 0.8 strong.

## Confidence in a judge's verdict

* Ask for the evidence; a verdict with no quoted evidence is low
  confidence.
* Sample the judge several times at a non-zero temperature; disagreement
  between samples is a confidence signal.
* Route low-confidence items to people.

## Keep the judge honest over time

* Anchor items with known scores in every run.
* Re-calibrate when the judge model, the rubric or the product changes.
* Log judge inputs and outputs; spot-check a few each week.
