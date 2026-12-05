#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/parser.py b/src/click/parser.py
index 6ce55a4..4fcbf7c 100644
--- a/src/click/parser.py
+++ b/src/click/parser.py
@@ -332,7 +332,7 @@ class _OptionParser:
             # prefixes are valid.
             if arg == "--":
                 return
-            elif arg[:1] in self._opt_prefixes and arglen >= 1:
+            elif arg[:1] in self._opt_prefixes and arglen > 1:
                 self._process_opts(arg, state)
             elif self.allow_interspersed_args:
                 state.largs.append(arg)
EOF
exit 0
