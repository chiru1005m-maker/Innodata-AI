#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/types.py b/src/click/types.py
index edff8c2..5d11e9f 100644
--- a/src/click/types.py
+++ b/src/click/types.py
@@ -615,7 +615,7 @@ class _NumberRangeBase(
         min: _FloatValueT_co | None = None,
         max: _FloatValueT_co | None = None,
         min_open: bool = False,
-        max_open: bool = True,
+        max_open: bool = False,
         clamp: bool = False,
     ) -> None:
         self.min = min
EOF
exit 0
