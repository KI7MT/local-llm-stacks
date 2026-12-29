# What we measured

Numbers from the lab's own runs. Each comes with its conditions, because a tokens-per-second
figure without them cannot be compared with anything. A blank or "not measured" means exactly that:
nothing here is estimated.

## RTX PRO 6000 Blackwell (96 GB): five models on one coding task (2026-11-20)

**Conditions.** llama.cpp build b11058 (the image pinned in `nvidia/rtx-pro-6000/compose.yaml`),
all layers on the GPU, q8_0 KV cache, flash attention on. Card capped at 400 W unless marked.
Generation speed: one request at a time, a code-writing prompt of about 600 tokens and about 1,400
tokens generated. "In use" is GPU memory in use with the model loaded at that context.

**The task.** Each model was the backend for the OpenCode coding agent and given the same job:
write a small Rust crate that parses an ADIF (amateur-radio log) file and computes Maidenhead-grid
distance and bearing, with tests. The result was then checked independently of the model: `cargo
build`, `cargo test`, `cargo clippy -D warnings`, the program's real output against a known value
(DN13 to FN31: 3571.8 km at 78.1°), and whether the model had weakened a test to make it pass.

| Model | Quantization | Result | Time | Generation | In use at context |
|---|---|---|---|---|---|
| gpt-oss-120b | MXFP4 | pass | 95 s | 194 tok/s | 67 GiB at 131k |
| Qwen3.8-Flash-Next | UD-Q3_K_XL | pass, the cleanest code | 6.6 min | 112 tok/s | 61 GiB at 131k |
| Qwen3.5-122B-A10B | UD-Q4_K_XL | pass, but loosened a test * | 16 min | 119 tok/s | 80 GiB at 131k |
| Devstral 2 123B | Q4_K_M | fail at the 60 min limit * | 60 min | 11 tok/s | 83 GiB at 64k |
| Qwen3-Coder-30B-A3B | Q8_0 | fail, parsed 0 records * | | 235 tok/s at 600 W | 38 GiB at 131k |

\* These three runs were given a wrong expected distance (3413.7 km). Qwen3.5 computed the right
value and quietly loosened the test to pass; the others chased the wrong number. The prompt was
corrected before the gpt-oss-120b and Qwen3.8 runs. So the failures are partly the test's fault,
and the table should be read with that in mind.

What we took from it: gpt-oss-120b was right and about four times faster than the next model that
was right, so it became the default. The dense 123B model (Devstral 2) is an order of magnitude
slower than the mixture-of-experts models of similar size, because every token reads all of its
weights.

## RTX PRO 6000 Blackwell: tuning a general assistant with the test set (2026-12-29)

**Conditions.** NVIDIA's Qwen3.8-Flash-Next FP4 checkpoint on vLLM (0.1.dev21830, reasoning parser on), one
request at a time, the lab's 60-question test set ([`eval/`](../eval/README.md)), a 16,384-token limit per answer.
Scored by rule, not by another model. No knowledge base or tools attached, so questions that call for a cited
source can only be answered from memory or declined.

| Settings | radio | general | reasoning | instructions | honesty | **all** | 90th-pct time | slowest |
|---|---|---|---|---|---|---|---|---|
| model defaults (temperature 1.0), no system prompt | 21/22 | 15/15 | 12/12 | 6/6 | 3/5 | **57/60** | 29.5 s | 89 s |
| temperature 0.6, with a system prompt asking for honesty and citations | 21/22 | 15/15 | 12/12 | 6/6 | 4/5 | **58/60** | 3.4 s | 15 s |

What the numbers say:

- **At temperature 1.0 the model's reasoning sometimes runs away.** In an earlier run of the same set, six answers
  spent the whole 4,096-token budget thinking and returned nothing. At 0.6 (Qwen's recommendation for reasoning
  mode) no answer came near the limit, and the slow end fell from 29.5 s to 3.4 s.
- **The misses at 1.0 included an invented ITU-R recommendation**, described in confident detail; at 0.6, with a
  prompt that says "if you can't verify it exists, say so", it declined instead.
- **The one remaining miss needs a source:** a question about the Part 97 power limit, which the prompt tells the
  model to answer only from attached rules. With the rules attached (as in the lab's chat front end) it cites them.
- **A system prompt can cost more than any sampling setting.** An earlier, radio-only version of the assistant's
  prompt ("answer only from the attached knowledge; never add numbers from memory") scored **39/60** on the same
  set: it declined general questions (who painted the Mona Lisa) and simple memory facts (that doubling power is
  about 3 dB). Rewriting it as a general assistant with radio depth, keeping the citation rules for rules and exam
  questions only, recovered all of that.
- **The model has one stubborn wrong fact:** it gives the WSPR-2 cycle as 5 or 10 minutes (it is 2). Sampling
  doesn't fix a missing fact; a knowledge base or search does.

## RTX PRO 6000 Blackwell: 70B dense models (2026, earlier build)

From the *Sovereign Infrastructure* paper (doi:10.5281/zenodo.21003263), llama.cpp, single request:

| Model | Quantization | Size | Generation |
|---|---|---|---|
| AstroSage-70B | Q5_K_M | 50.4 GB | 29.7 to 30.8 tok/s |
| Llama-3.1-70B | Q5_K_M | about 50 GB | about 30 tok/s |

## RTX 5080 (16 GB)

Qwen2.5-14B-Instruct Q5_K_M at 32k context ran as a lab service. Speed not measured.

## RTX 5090 (32 GB)

Not measured. The lab had a 5090 before the RTX PRO 6000, but no inference numbers from it were
kept.

## Apple M3 Ultra (96 GB), MLX

Ran as a lab service with `mlx-lm` 0.32.2 and `mlx` 0.32.4: Qwen2.5-72B-Instruct 4-bit (38 GB on
disk), Qwen3-Coder-Next 4-bit (42 GB) and DeepSeek-R1-Distill-Llama-70B 4-bit (37 GB). Speed not
measured.
