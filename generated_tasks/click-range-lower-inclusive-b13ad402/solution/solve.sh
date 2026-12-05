#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/types.py b/src/click/types.py
index d5cef87..5d11e9f 100644
--- a/src/click/types.py
+++ b/src/click/types.py
@@ -614,7 +614,7 @@ class _NumberRangeBase(
         self,
         min: _FloatValueT_co | None = None,
         max: _FloatValueT_co | None = None,
-        min_open: bool = True,
+        min_open: bool = False,
         max_open: bool = False,
         clamp: bool = False,
     ) -> None:
EOF
exit 0
