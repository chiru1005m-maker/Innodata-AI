#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/core.py b/src/click/core.py
index 8bd7a02..c3efc74 100644
--- a/src/click/core.py
+++ b/src/click/core.py
@@ -781,7 +781,7 @@ class Context:
         new instance of `object_type` if it does not exist.
         """
         rv = self.find_object(object_type)
-        if rv is not None:
+        if rv is None:
             self.obj = rv = object_type()
         return rv
 
diff --git a/src/click/decorators.py b/src/click/decorators.py
index e52a758..c1f2d56 100644
--- a/src/click/decorators.py
+++ b/src/click/decorators.py
@@ -79,7 +79,7 @@ def make_pass_decorator(
             else:
                 obj = ctx.find_object(object_type)
 
-            if obj is not None:
+            if obj is None:
                 raise RuntimeError(
                     "Managed to invoke callback without a context"
                     f" object of type {object_type.__name__!r}"
EOF
exit 0
