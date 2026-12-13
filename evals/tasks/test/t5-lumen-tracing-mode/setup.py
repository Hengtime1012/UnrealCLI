import sys

import unreal

# Remember the live value before the agent starts, so the check can tell whether the task changed it.
sys._ucli_t5_lumen_tracing = unreal.SystemLibrary.get_console_variable_string_value("r.Lumen.TraceMeshSDFs")
sys._ucli_t5_lumen_tracing
