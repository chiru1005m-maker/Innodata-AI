#!/bin/bash
# Reference solution: restores the original (pre-bug) behaviour.
set -euo pipefail
cd /app
git apply --whitespace=nowarn << 'EOF'
diff --git a/src/click/core.py b/src/click/core.py
index 914ca76..c3efc74 100644
--- a/src/click/core.py
+++ b/src/click/core.py
@@ -1034,7 +1034,7 @@ class Command:
     context_class: type[Context] = Context
 
     #: the default for the :attr:`Context.allow_extra_args` flag.
-    allow_extra_args = True
+    allow_extra_args = False
 
     #: the default for the :attr:`Context.allow_interspersed_args` flag.
     allow_interspersed_args = True
EOF
exit 0
