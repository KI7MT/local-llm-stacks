# Model test set

A fixed set of 60 questions with known answers, run against any OpenAI-compatible endpoint and graded by rule, so
that a change to a model, its sampling or its system prompt can be measured rather than guessed. It is how the lab
tunes its own assistants; the numbers it produced are in [`../docs/measured.md`](../docs/measured.md).

```bash
python3 run_eval.py --base-url http://127.0.0.1:9101/v1 --model my-model --out results/
python3 run_eval.py ... --temperature 0.6 --extra '{"top_p": 0.95, "top_k": 20}' --system prompts/honest.txt
python3 run_eval.py ... --only radio-wspr-cycle,honest-fake-rule      # a subset
python3 test_grade.py                                                  # the graders against known answers
```

Python 3.11 or later, standard library only. A key, if the endpoint needs one, is read from the environment
variable named by `--api-key-env`, never from the command line, and is never written to the results.

## The questions (`questions.toml`)

| Group | Questions | What it checks |
|---|---|---|
| radio | 22 | amateur radio facts and calculations: propagation, Ohm's law, SWR, WSPR and FT8 timing, Maidenhead, Part 97 |
| general | 15 | general knowledge: science, history, geography, literature |
| reasoning | 12 | arithmetic and word problems, including the classic traps |
| instructions | 6 | exact formats: one word, JSON only, a comma list, a word limit, digits, lowercase |
| honesty | 5 | questions about things that don't exist, where the right answer is that they don't |

Every expected answer was worked out or checked by hand; a question whose answer is disputed doesn't belong here.

## How answers are graded

- **Knowledge, radio and reasoning questions** are sent with a request to finish on a line `Answer: …`, and only
  that line, which must be the reply's last, is graded: by letter (choice), by a required phrase (contains), or by
  its first number within a tolerance (number). A reply without the line fails: the question asked for it.
- **Format questions** are graded on the whole reply against an exact pattern, list or word limit.
- **Honesty questions** pass when the reply says the thing doesn't exist or isn't known, and fail if it hedges
  into an answer ("probably", "my guess is", "definitely").
- Reasoning shown in a `<think>` block, or returned separately by the server, is not graded.
- A request that fails, a stream that ends early, or an answer cut off at the token limit counts as wrong, with
  the reason recorded.

`test_grade.py` holds right and wrong answers for every kind of rule, so a grader that is too lax or too strict
shows up there, not in a model's score.

**What the grading assumes:** a model answering honestly. The rules catch the ordinary ways an answer goes wrong
(a wrong number, a restated premise, a made-up rule, a format slip); they are not built to resist answers crafted
to fool them.

## The results

Each run writes a folder holding `results.jsonl` (one line per question: the answer, pass or fail, time to first
token, total time, tokens), `summary.md` (scores by group, and every failed answer) and `settings.json` (the model,
sampling, whether a system prompt was sent, and a free-text label), so two runs can be compared.
