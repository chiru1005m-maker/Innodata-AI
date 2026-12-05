#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/types.py b/src/click/types.py
index 433654d..5d11e9f 100644
--- a/src/click/types.py
+++ b/src/click/types.py
@@ -355,7 +355,7 @@ class Choice(ParamType[_ValueT_co], t.Generic[_ValueT_co]):
     case_sensitive: bool
 
     def __init__(
-        self, choices: cabc.Iterable[_ValueT_co], case_sensitive: bool = False
+        self, choices: cabc.Iterable[_ValueT_co], case_sensitive: bool = True
     ) -> None:
         self.choices = tuple(choices)
         self.case_sensitive = case_sensitive
EOF
exit 0
