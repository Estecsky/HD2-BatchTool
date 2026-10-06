"""骨架识别与无 UI 错误类型。"""

from .constants import (
    RIG_KIND_PROP,
    THIRD_PERSON,
    THIRD_PERSON_RIG_ID,
)


class HD2BTError(RuntimeError):
    """可直接显示给用户的预期错误。"""


def parse_int_property(obj, key):
    value = obj.get(key)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_WORKING_BONES = frozenset({'hips', 'l_clavicle', 'r_clavicle', 'attach_hand_l', 'attach_hand_r'})


def require_working_armature(obj):
    """Validate the supported body structure without a manual classification override."""
    if obj is None or obj.type != "ARMATURE":
        raise HD2BTError("请先激活一个骨架对象")
    missing = sorted(_WORKING_BONES - set(obj.data.bones.keys()))
    if missing:
        raise HD2BTError("当前骨架不符合潜兵工作骨架结构，缺少：" + "、".join(missing)
                         + "。请使用本插件导入的工作骨架，并确认活动对象正确")
    return obj


def is_hd2_armature(obj):
    """按潜兵特有属性/骨表识别游戏骨架，不依赖对象名或用户选择顺序。"""

    if obj is None or obj.type != "ARMATURE":
        return False
    if obj.get("HD2BT_WorkingRig") or obj.get(RIG_KIND_PROP) == THIRD_PERSON:
        return True
    if obj.get("HD2BT_PoseSystem") == "BODY_POSE_V1":
        return True
    ids = {
        value for value in (
            parse_int_property(obj, "BonesID"),
            parse_int_property(obj, "StateMachineID"),
        ) if value is not None
    }
    if THIRD_PERSON_RIG_ID in ids:
        return True
    names = set(obj.data.bones.keys())
    return _WORKING_BONES <= names
