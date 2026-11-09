"""Keep experimental shape-key authoring disabled in the public workflow."""

from ..utils.utils import HD2BTError


def require_shape_key_export(objects):
    names = sorted({obj.name for obj in objects if obj.type == "MESH"
                    and obj.data.shape_keys is not None})
    if names:
        raise HD2BTError(
            "公开版暂不支持形态键处理，已取消操作：" + "、".join(names)
            + "。请先应用或移除形态键（包括 Basis）后重试"
        )
