# Compact Smooth BS32 stage diagnostic — bf98b50

Strict capture and offline parse PASS: 16 ranks × 3 samples = 48 captures / 48 raw / 2688 core records. Native/test bf98b50c4651985f9cba6137ccf4fbda20f3438f; ON wheel SHA256 5384dff2688b79875326d4a041d52a9a3cb7e42706caa1838fde849ca314690a. Capture green-41ffa7de; summary green-d192aff3, 2026-12-06T12:50:53.063960 UTC. Strict INT8/FP32 bits, repeats3, input table/route hashes, raw tags, roles, stage order and count/byte checks passed; exit0/postidle. Formal OFF00c unchanged/perf paused.

All times below are instrumented within-core spans converted at assumed 1GHz, not calibrated or aligned kernel latency. Accumulated spans overlap: SourceReuse includes all Acquire(source/relay/drain), Quant/Prepare/OutputIssue are Scalar-visible envelopes and not exclusive engine busy time. No cross-core/rank absolute-clock subtraction or global-last-finish claim. Totals below sum core observations for accounting, not elapsed critical path.

## Role envelopes

| Role | Core observations | Local duration mean/max (us) | Largest envelopes mean/max (us) |
|---|---:|---:|---|
| sender | 1152 | 15.109055 / 23.065 | role: 14.351082/22.290; relay: 5.642223/12.777; source: 3.887467/11.763; drain: 2.182394/7.784 |
| receiver_producer | 768 | 22.965187 / 28.414 | role: 22.203891/27.610; receive: 14.067148/22.975; after_first_ready: 12.044384/19.932; counts_wait: 5.560806/9.745 |
| receiver_relay | 288 | 22.575875 / 27.544 | role: 21.829177/26.733; receive: 13.553215/18.886; after_first_ready: 11.741774/17.613; control: 3.749774/6.933; counts_wait: 3.447406/7.955 |
| receiver_only | 480 | 22.998581 / 28.906 | role: 22.232315/28.257; receive: 14.025892/20.182; after_first_ready: 12.203100/18.530; counts_wait: 7.104721/10.995 |

## Accumulated counters

| Role | Counter | Total ticks | Mean ticks/core | Max ticks/core | Mean/max us/core (assumed) |
|---|---|---:|---:|---:|---:|
| sender | SourceStage | 3630789 | 3151.726562 | 10790 | 3.151727/10.790 |
| sender | SourceLoadWait | 7915 | 6.870660 | 11 | 0.006871/0.011 |
| sender | SourceIssue | 541838 | 470.345486 | 783 | 0.470345/0.783 |
| sender | SourceReuse_allAcquire | 2311401 | 2006.424479 | 7591 | 2.006424/7.591 |
| sender | RelayMirrorWait | 4166910 | 3617.109375 | 11254 | 3.617109/11.254 |
| sender | RelayLoad | 934007 | 810.769965 | 1469 | 0.810770/1.469 |
| sender | RelayIssue | 1249932 | 1085.010417 | 1781 | 1.085010/1.781 |
| sender | SenderDrain | 2508831 | 2177.804688 | 7779 | 2.177805/7.779 |
| receiver_producer | Probe | 3260938 | 4246.013021 | 11177 | 4.246013/11.177 |
| receiver_producer | Prepare | 66735 | 86.894531 | 167 | 0.086895/0.167 |
| receiver_producer | Quant | 5123958 | 6671.820312 | 10343 | 6.671820/10.343 |
| receiver_producer | OutputIssue | 188034 | 244.835938 | 381 | 0.244836/0.381 |
| receiver_producer | ReceiverReuse | 421559 | 548.904948 | 679 | 0.548905/0.679 |
| receiver_producer | ReceiverLoad | 252079 | 328.227865 | 510 | 0.328228/0.510 |
| receiver_producer | Resident | 321378 | 418.460938 | 960 | 0.418461/0.960 |
| receiver_relay | Probe | 1102586 | 3828.423611 | 8226 | 3.828424/8.226 |
| receiver_relay | Prepare | 26675 | 92.621528 | 276 | 0.092622/0.276 |
| receiver_relay | Quant | 1919971 | 6666.565972 | 8768 | 6.666566/8.768 |
| receiver_relay | OutputIssue | 71026 | 246.618056 | 380 | 0.246618/0.380 |
| receiver_relay | ReceiverReuse | 161936 | 562.277778 | 715 | 0.562278/0.715 |
| receiver_relay | ReceiverLoad | 93363 | 324.177083 | 444 | 0.324177/0.444 |
| receiver_relay | Resident | 125167 | 434.607639 | 991 | 0.434608/0.991 |
| receiver_only | Probe | 2027091 | 4223.106250 | 9049 | 4.223106/9.049 |
| receiver_only | Prepare | 43478 | 90.579167 | 234 | 0.090579/0.234 |
| receiver_only | Quant | 3189400 | 6644.583333 | 9274 | 6.644583/9.274 |
| receiver_only | OutputIssue | 119217 | 248.368750 | 429 | 0.248369/0.429 |
| receiver_only | ReceiverReuse | 271110 | 564.812500 | 799 | 0.564813/0.799 |
| receiver_only | ReceiverLoad | 155778 | 324.537500 | 492 | 0.324538/0.492 |
| receiver_only | Resident | 199133 | 414.860417 | 1047 | 0.414860/1.047 |

## Validated counters

Sender totals: SourceTokens1536, DirectCalls7776, FirstHopCalls1527, RelayTokens1527, RelayCalls4512; SourceInputBytes11059200, SourceOutputBytes76210176, RelayOutputBytes36962304. These counters exclude route/count/flag-poll/epoch/profile traffic.

| Receiver role | OutputRows | ResidentLoads | ProbeCalls | ProbeTasks | InputBytes | OutputBytes |
|---|---:|---:|---:|---:|---:|---:|
| producer | 6144 | 1248 | 4994 | 12907 | 47185920 | 22044672 |
| relay | 2304 | 480 | 1590 | 4184 | 17694720 | 8266752 |
| only | 3840 | 768 | 3048 | 7698 | 29491200 | 13777920 |

ReadyTasks equals OutputRows in each receiver role. Byte identities sourceInput=7200/loadedToken; source/relay output=8192/copy; receiverInput=7680/load; receiverOutput=3588/row are parser checked.

## Longest local-duration core per capture

Role distribution: receiver_producer26, receiver_relay2, receiver_only20, sender0. This is the largest local duration in each capture, not the globally last finishing core.

Core distribution: 25:2, 26:1, 28:5, 29:3, 30:1, 32:7, 33:3, 36:3, 39:1, 43:2, 47:10, 52:5, 53:1, 54:3, 55:1.

## Interpretation

Receiver-side receive/after-first-ready envelopes dominate these local observations. Quant and Probe are substantial measured Scalar envelopes; counts wait and Sender relay mirror wait also appear. They are optimization leads, not a demonstrated global critical path or a causal attribution of formal OFF latency. No new device experiment is authorized by this report.

## Artifacts

Raw/sample capture root: `/root/deepep-build-validation/smooth-stage-profile-bf98b50-capture-host79-20261206-v1/expert/group-BS32/outputs/ep16-2x8p-bf98b50c-host79-BS32-1796561256440163640/case_00000/normal/ll_reference_profile/dispatch`
Offline directory: `/root/deepep-build-validation/smooth-stage-profile-bf98b50-capture-host79-20261206-v1/expert/group-BS32/offline-stage-summary-v1`

- cores.csv SHA256 464536bb202caa1eeebed022183cbf0406a5fdeac3d356434cfd43648a98a68f
- summary.json SHA256 4c17b7d854289f7a7dbdd8809da2f25e59172fbcf8a95be7e44d21d2bbdef748
- summary.md SHA256 721aee87d9c879d243158cb0db70043dc4a56974f44c0922a8b2077b94269c61

Failure provenance: original b8c JIT namespace error preserved (raw0/parsed0); bf98 is a new fixed candidate, no header/cache replacement. Initial CPU probe context failure was resolved by framework preload without rebuilding its b8c wheel. New bf98 ON build and capture were independent. Workspace scripts are being delivered to the session Git branch after validation, per user instruction.
