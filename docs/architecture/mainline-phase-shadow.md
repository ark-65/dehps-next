# Mainline phase shadow

Run `scripts/mainline-phase-shadow.sh freeze` once to pin the current retained 7+2 parent, its dataset and score hashes, and the phase implementation. Run `replay` for the last 300 issues of that snapshot and `forward` for verified pre-draw seals. The user timer runs the latter against the installed release. The local Qwen provider uses its active digest and its single generation slot. Admission observes the Next draw window and fresh host resource checks. The replay shares the bounded training slice with production. Reports, oracle labels, shadow outcomes and provider responses stay in the private operations ledger.

## Boundaries and reference series

Each historical issue has one reference from the pinned recipe. Reuse verified scores at their original offsets and fit missing origins from the legal prefix with the parent's seed plus the original offset. Recipe selection itself is retrospective. For forward observations, require a seal before the official draw, an effective draw with the same official source and one unambiguous reference. A missing issue or change of output contract starts a new series. Preserve Top1 and Top2 semantics.

Use a five-issue mean of best red matches and a separate five-issue blue hit rate. The reference distribution contains the preceding 100 rolling five-issue means, ending before the current five issues. Compare against nearest-rank deciles with strict inequalities. Two consecutive readings beyond the same decile confirm a phase. A signal fires once per excursion. If both colors confirm together, retain both signals and judge red. The new segment starts four draws before confirmation. Start verification on the following issue. Prior cases must have both their segment end and five-issue outcome before the current short window.

## Judgments and scoring

Freeze the actual provider request and response. Each model choice names an estimate from the long mean, short mean, comparable case or contrary case, or abstains. A citation identifies an input issue. Free text is the model's interpretation. Numerical scores come from the cited records. Compare the next five-issue realized mean with the estimate. Absolute error above 0.4 best red matches or 0.2 blue hits falsifies the judgment. Pass the most recent matured judgment available at each confirmation, its original response and settlement to the next call. Its acknowledgement identifies the received case.

For aggregate comparisons, each covered issue contributes once to both controls. Use the latest applicable confirmed phase, its chosen metric and absolute per-issue error. Abstentions, absent judgments and invalid responses have separate counts. The complete segment table includes overlaps, coverage, each confirmation, five-issue outcome and unclosed tail. Immutable requests without a terminal receipt remain incomplete. Historical judgments have no pre-draw predictive standing. The forward series must accumulate its own warmup; historical cases never stand in for missing forward observations.

## Report workspaces

For standalone Node reports use `scripts/run-report-build.sh /path/to/build.mjs /path/to/node_modules` with the intended input/output directory as the working directory. The wrapper copies the module and creates its dependency link under Next staging for the duration of the build. The owned application scanner records the relative path of any disallowed link and keeps admission on hold until its next complete sample.

Run `verify-replay` or `verify-forward` to compare the settlement with the exact input and response of the first subsequent call that received it. If the response missed the acknowledgement, a separate local check asks Qwen to identify the old issue and classify its error without disclosing the verdict. Its receipt preserves the original failed acknowledgement.

## Grounded settlement and matched judgments

The next reader gives Qwen a verified settlement card with the previous judgment's issue, metric, chosen method, forecast, observed five-draw mean, absolute error, tolerance and outcome. The application calculates the error at full precision. The reader checks what the model returned against that record. Previous model prose and its acknowledgement of still earlier feedback are excluded from the new input. The choice for the current phase remains free, including abstention.

The v4 study uses the same pinned parent and a disjoint 420-issue interval immediately preceding the v3 replay. Run the `ground-prepare`, `ground-freeze`, `ground-diagnose` and `ground-compare` modes of the phase launcher. Preserve old-case ablations separately. Freeze the 420 issue IDs, source identities, local model digest, generation settings and selection rule before validation calls. For the first six confirmations with a settled five-draw horizon, send one real-feedback arm and one withheld-feedback arm at the same seed and alternate their execution order. Only the latest already matured judgment from the informed arm can supply feedback. Each arm seals its input before inference. An interrupted request remains incomplete.

Report factual acknowledgement for both inputs, eligible pair counts, the numerical difference between estimates and paired five-draw absolute errors. To qualify the reader for forward shadow use, all twelve calls must pass validation and at least one same-metric pair must change its estimate in the direction of the prior signed error. Changing choice labels at identical values does not count. Subsequent forward runs use separate versioned receipts and only actual pre-draw seals. The comparison never promotes a prediction model.
