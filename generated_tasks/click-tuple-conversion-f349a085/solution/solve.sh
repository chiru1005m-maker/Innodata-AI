#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/types.py b/src/click/types.py
index 9550957..5d11e9f 100644
--- a/src/click/types.py
+++ b/src/click/types.py
@@ -1274,7 +1274,9 @@ class Tuple(CompositeParamType[tuple[t.Any, ...]]):
                 ctx=ctx,
             )
 
-        return value
+        return tuple(
+            ty(x, param, ctx) for ty, x in zip(self.types, value, strict=False)
+        )
 
 
 def _guess_type(
EOF
exit 0
