"""Scene-local opt-in shared with AQSDK; absent/older settings fail closed."""

from ..utils.utils import HD2BTError


def require_shape_key_export(objects, scene=None):
    if scene is None:
        import bpy
        scene = bpy.context.scene
    settings = getattr(scene, "hd2bt_settings", None)
    if getattr(settings, "shape_key_export_mode", "DISABLED") == "ENABLED":
        return
    names = sorted({obj.name for obj in objects if obj.type == "MESH"
                    and obj.data.shape_keys is not None})
    if names:
        raise HD2BTError(
            "导出形态键当前为“不导出”，已取消处理：" + "、".join(names)
            + "。请在“潜兵工作骨架”下将“导出形态键”设为“导出”，或先应用/移除形态键（包括 Basis）；源模型未修改"
        )
