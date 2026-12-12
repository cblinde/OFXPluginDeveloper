# Fault-injection table: the generator's two ladders (row 137)

Date: 2026-12-12. Tool: `tools/check-generator-stages.py`.
Logs: [`generator-stages.log`](generator-stages.log), [`run-tests.log`](run-tests.log).

Each fault is one edit in its own real copy of `templates/minimal-generator-ofx/test`
(`cp -r`, no hard links, no writes into the working tree), made under the system
temporary folder and deleted afterwards. The check ran from the real tree with
`--bat` and `--sh` pointing into the copy. A clean copy of the whole tree ran
`tools/check-docs.py --root` and the check itself, both at exit 0.

| Fault (one edit in a real copy) | Exit | What failed, with file and line |
| --- | --- | --- |
| clean copy of the whole tree | 0 | `check-docs: 47 documents, 0 problems`; `check-generator-stages: 9 stage(s), the two ladders agree` |
| the `[7/9]` stage line deleted from `run-tests.bat` | 1 | `…/missing-stage/test/run-tests.bat:23: stages run [1, 2, 3, 4, 5, 6, 8, 9], not 1..8 in order`; `…:23: 8 stage(s) carry a different total in the [n/N] label`; `…/missing-stage/test/run-tests.sh:105: stage 7 ('the mask clip: bounds inset, so the window has pixels no mask covers') exists on one platform only` |
| stage 5 renumbered to 4 in `run-tests.sh` | 1 | `…/renumbered-ladder/test/run-tests.sh:31: stages run [1, 2, 3, 4, 4, 6, 7, 8, 9], not 1..9 in order`; `…/run-tests.bat:57: stage 4 is 'the frame in the two legal image layouts' here and 'the two controls must not match' in …sh; the run logs cannot be compared`; `…/run-tests.bat:61: stage 5 ('the two controls must not match') exists on one platform only` |
| stage 3 renamed in `run-tests.bat` | 1 | `…/renamed-stage/test/run-tests.bat:46: stage 3 is 'compiling the shared harness' here and 'compiling the shared contract harness (sanitizer: ${SANITIZE:-none})' in …sh; the run logs cannot be compared` |

## The divergence this check found in the tree

Before this pass, stage 2 was `the binary16 conversion snippet against the platform
conversion` in the `.bat` and `the documented binary16 conversion against the
platform conversion` in the `.sh`. The first run of the check failed on exactly that
line (`run-tests.bat:43`); both ladders now print `the binary16 conversion against
the platform conversion`.

## What is not proven here

The `.bat` ladder itself was not executed by this check: the suite runs it on
Windows through the template's own stage in `run-tests.sh`, and this pass changed
only two label strings in it. The check compares the two files, so a stage that
exists in both but does nothing is outside what it can see.
