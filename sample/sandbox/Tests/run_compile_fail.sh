#!/bin/bash
# Each cf_*.cpp tries to modify the model from "client" code and MUST fail to compile *because of
# access/const rules* (the error text is checked). ok_*.cpp are controls and MUST compile.
CXX="$1"; FLAGS="$2"
cd "$(dirname "$0")/.." || exit 2
bad=0; total=0
for f in Tests/compile_fail/cf_*.cpp; do
  total=$((total+1))
  out=$($CXX $FLAGS -fsyntax-only "$f" 2>&1); rc=$?
  if [ $rc -eq 0 ]; then echo "  FAIL  $(basename $f) compiled, but must be rejected"; bad=$((bad+1))
  elif echo "$out" | grep -qE "fatal error|file not found|undeclared identifier|use of undeclared"; then echo "  FAIL  $(basename $f) failed for the wrong reason:"; echo "$out" | grep error | head -2; bad=$((bad+1))
  elif echo "$out" | grep -qE "const|private|protected|no member|cannot bind|no viable"; then echo "  ok    $(basename $f) rejected: $(echo "$out" | grep -m1 error | sed 's/.*error: //' | cut -c1-90)"
  else echo "  FAIL  $(basename $f) rejected with unexpected message:"; echo "$out" | grep error | head -2; bad=$((bad+1)); fi
done
for f in Tests/compile_fail/ok_*.cpp; do
  total=$((total+1))
  if out=$($CXX $FLAGS -fsyntax-only "$f" 2>&1); then echo "  ok    $(basename $f) compiles"; else echo "  FAIL  $(basename $f) should compile:"; echo "$out" | grep error | head -3; bad=$((bad+1)); fi
done
echo "compile-time access checks: $((total-bad))/$total as expected"
[ $bad -eq 0 ]
