"""Creates the sandbox project the measurements in this repository were taken on.

The sandbox is Epic's Third Person Blueprint template plus a few of the template content
packs that ship with the engine. Template content is Epic's, so it is not stored in this
repository: this module copies it from your own engine install into a folder you choose.
Keep that folder out of version control.
"""

from __future__ import annotations

import json
import os
import shutil

TEMPLATE = "TP_ThirdPersonBP"
# (detail level, pack) under <Engine>/Templates/TemplateResources; mounted as /Game/<pack>.
CONTENT_PACKS = (
    ("High", "Characters"),
    ("High", "LevelPrototyping"),
    ("High", "Input"),
    ("Standard", "Variant_Combat"),
    ("Standard", "Variant_Platforming"),
    ("Standard", "Variant_SideScroller"),
)
BASE_PLUGINS = ("PythonScriptPlugin", "ModelContextProtocol", "ToolsetRegistry", "AllToolsets", "GameplayStateTree", "ControlRig", "FullBodyIK")


class SandboxError(RuntimeError):
    pass


def create_sandbox(engine_root: str, out_dir: str, name: str = "Sandbox", engine_association: str = "5.9", plugin_dir: str | None = None) -> str:
    """Create ``<out_dir>/<name>.uproject`` from the engine's templates and return its path.

    ``plugin_dir`` is a folder that contains the ``UnrealCLI`` plugin folder; when given,
    the project loads the plugin from there and enables it.
    """
    if plugin_dir and not os.path.isfile(os.path.join(plugin_dir, "UnrealCLI", "UnrealCLI.uplugin")):
        # Checked before anything is created: a wrong folder would give a project that
        # silently runs without the plugin.
        raise SandboxError(f"{plugin_dir} does not contain the UnrealCLI plugin (UnrealCLI/UnrealCLI.uplugin)")
    template = os.path.join(engine_root, "Templates", TEMPLATE)
    if not os.path.isdir(template):
        raise SandboxError(f"template not found: {template}")
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise SandboxError(f"{out_dir} already exists and is not empty")
    os.makedirs(out_dir, exist_ok=True)
    shutil.copytree(os.path.join(template, "Config"), os.path.join(out_dir, "Config"))
    shutil.copytree(os.path.join(template, "Content"), os.path.join(out_dir, "Content"))
    definitions = os.path.join(out_dir, "Config", "TemplateDefs.ini")
    if os.path.exists(definitions):
        os.remove(definitions)
    for level, pack in CONTENT_PACKS:
        source = os.path.join(engine_root, "Templates", "TemplateResources", level, pack, "Content")
        if os.path.isdir(source):
            shutil.copytree(source, os.path.join(out_dir, "Content", pack))

    plugins = [{"Name": plugin, "Enabled": True} for plugin in BASE_PLUGINS]
    project: dict[str, object] = {
        "FileVersion": 3,
        "EngineAssociation": engine_association,
        "Category": "",
        "Description": "UnrealCLI sandbox, generated from the Third Person template. Do not commit.",
        "Plugins": plugins,
    }
    if plugin_dir:
        project["AdditionalPluginDirectories"] = [os.path.abspath(plugin_dir).replace("\\", "/")]
        plugins.append({"Name": "UnrealCLI", "Enabled": True})
    path = os.path.join(out_dir, f"{name}.uproject")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(project, handle, indent="\t")
    return path
