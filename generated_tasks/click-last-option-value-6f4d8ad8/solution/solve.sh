#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/parser.py b/src/click/parser.py
index eb7c79c..4fcbf7c 100644
--- a/src/click/parser.py
+++ b/src/click/parser.py
@@ -434,7 +434,7 @@ class _OptionParser:
 
         value: str | cabc.Sequence[str] | T_UNSET | T_FLAG_NEEDS_VALUE
 
-        if len(state.rargs) <= nargs:
+        if len(state.rargs) < nargs:
             if option.obj._flag_needs_value:
                 # Option allows omitting the value.
                 value = FLAG_NEEDS_VALUE
EOF
exit 0
