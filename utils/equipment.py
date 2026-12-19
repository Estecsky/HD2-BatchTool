"""独立挂点的编辑、装配和导出。矩阵统一为列向量、米，存储前三行。"""

import json
import math

import bpy
from mathutils import Euler, Matrix

from .constants import addon_root
from .reference import _matrix34_values
from .rigging import apply_bone_object_matrices
from .utils import HD2BTError, is_hd2_armature


# 11 个选择入口，9 个实际收纳骨。发射井遥控器和引爆器共用 PDA 的骨。
GROUPS = {
    "primary": ("主武器", "sling"),
    "support1": ("支援武器1", "support_mg"),
    "support2": ("支援武器2", "support"),
    "secondary": ("副武器", "pistol"),
    "melee": ("副武器 2", "target_designator"),
    "sample": ("样本容器", "attach_samplepouch"),
    "pda": ("PDA", "attach_intelpad"),
    "silo": ("独立发射井遥控瞄准器", "attach_intelpad"),
    "c4": ("C4 / BOM-30 引爆器", "attach_intelpad"),
    "utility": ("工具槽", "attach_utility_slot"),
    "backpack": ("背包", "backpack"),
}
EQUIPMENT_SLOTS = {
    GROUPS[group][1]: (GROUPS[group][0], parent)
    for group, parent in (
        ("primary", "spine2"), ("support1", "chest"), ("support2", "chest"),
        ("secondary", "r_thigh"), ("melee", "spine1"), ("sample", "spine1"),
        ("pda", "spine1"), ("utility", "spine1"), ("backpack", "chest"),
    )
}
MOUNTS = {
    "chest": "胸部 (chest)", "spine2": "上半身 (spine2)",
    "spine1": "腰部 (spine1)", "r_thigh": "右大腿 (r_thigh)",
}
_ASSETS = addon_root() / "assets"
_MANIFEST = json.loads((_ASSETS / "reference_manifest.json").read_text(encoding="utf-8"))
_REST = _MANIFEST["equipment_rest_armature_3x4"]
_STOW = _MANIFEST["equipment_stowed_armature_3x4"]
_PLACEMENTS = json.loads((_ASSETS / "equipment_placements.json").read_text(encoding="utf-8"))
PRESETS = _PLACEMENTS["presets"]
CATALOG = json.loads((_ASSETS / "equipment_catalog.json").read_text(encoding="utf-8"))
MODELS = {group: {item["unit"]: item for item in rows} for group, rows in CATALOG.items()}
_ORIGINAL = "hd2bt_equipment_original"
_SAVED = "hd2bt_equipment_saved"
_ENABLED = "hd2bt_equipment_enabled"
_GROUP = "hd2bt_equipment_group"
_PRESET = "hd2bt_preset_"
_WEAPON_OFFSETS = "hd2bt_weapon_offsets"
_ZERO_OFFSET = (0.0,) * 6


def matrix34(values):
    return Matrix((values[:4], values[4:8], values[8:], (0, 0, 0, 1)))


def target_armature(context):
    """选中装备网格时仍使用场景指定的工作骨架，禁止跨场景操作。"""
    if context is None or context.scene is None:
        return None
    target = context.scene.hd2bt_settings.equipment_armature
    if target is not None and context.scene.objects.get(target.name) == target and is_hd2_armature(target):
        return target
    active = context.active_object
    return active if is_hd2_armature(active) else None


def equipment_bones(armature):
    data = armature.data
    return data.edit_bones if data.is_editmode else data.bones


def _armature_matrix(bone):
    # EditBone.matrix 包含编辑模式下尚未提交的改动。PoseBone.matrix 包含姿态，不能用。
    return bone.matrix_local if hasattr(bone, "matrix_local") else bone.matrix


def _different(matrix, reference):
    # T-pose 烘焙和 EditBone 的 head/tail/roll 往返会产生微小旋转误差。
    return any(not math.isclose(value, original, abs_tol=2e-5)
               for value, original in zip(_matrix34_values(matrix), reference))


def _apply(armature, frames):
    """按骨架空间批量设置挂点，切换安装位置时保持骨架空间的位姿不跳动。"""
    bones = equipment_bones(armature)
    matrices, parents = {}, {}
    for name, (parent, values) in frames.items():
        bone = bones.get(name)
        if bone is None:
            continue
        if parent not in MOUNTS or parent not in bones:
            raise HD2BTError(f"挂点 {name} 缺少安装位置 {parent}")
        if bone.use_connect or any(child.use_connect for child in bone.children):
            raise HD2BTError(f"请先断开 {name} 与父子骨的连接，避免影响相邻骨骼")
        if not bone.parent or bone.parent.name not in MOUNTS:
            raise HD2BTError(f"挂点 {name} 的父骨不在支持的安装位置中")
        parents[name] = parent
        matrices[name] = matrix34(values)
    if not matrices:
        return
    mirror = armature.data.use_mirror_x
    try:
        armature.data.use_mirror_x = False
        if armature.mode == "EDIT":
            for name, matrix in matrices.items():
                bone = bones[name]
                length = bone.length
                bone.parent = bones[parents[name]]
                bone.matrix = matrix
                bone.length = length
        else:
            apply_bone_object_matrices(armature, matrices, parents=parents)
    finally:
        armature.data.use_mirror_x = mirror


def _snapshot(armature):
    return {name: [bone.parent.name if bone.parent else "", list(_matrix34_values(_armature_matrix(bone)))]
            for name, bone in equipment_bones(armature).items() if name in EQUIPMENT_SLOTS}


def _defaults(reference):
    return {name: [parent, reference[name]] for name, (_, parent) in EQUIPMENT_SLOTS.items()}


def set_enabled(armature, enabled):
    data = armature.data
    if bool(data.get(_ENABLED)) == enabled:
        return
    group = active_group(armature)
    current = _snapshot(armature)
    if enabled:
        target = _defaults(_STOW)
        # 临时关闭只还原制作前的骨位。重新打开时恢复已编辑的挂点。
        target.update(json.loads(data.get(_SAVED, "{}")))
        _apply(armature, target)
        data[_ORIGINAL] = json.dumps(current)
    else:
        target = _defaults(_REST)
        target.update(json.loads(data.get(_ORIGINAL, "{}")))
        edited = {name: current[name] for name in changed_equipment(armature)}
        _apply(armature, target)
        data[_SAVED] = json.dumps(edited)
        if _ORIGINAL in data:
            del data[_ORIGINAL]
        from .equipment_preview import clear_preview
        clear_preview(armature)
    data[_ENABLED] = enabled
    # 在物体模式恢复骨位时会临时进入编辑模式，不能让之前的活动骨替换当前装备。
    if armature.mode == "OBJECT":
        set_active_group(armature, group)


def changed_equipment(armature):
    """只对实际收纳骨计数。旧版已开启的工程继续沿用其原基准直到下一次切换。"""
    data = armature.data
    if not data.get(_ENABLED, False):
        return {}
    baseline = _STOW if _ORIGINAL in data else _REST
    bones = equipment_bones(armature)
    changed = {}
    for name, (_, parent) in EQUIPMENT_SLOTS.items():
        bone = bones.get(name)
        if bone is None:
            continue
        matrix = _armature_matrix(bone)
        if not bone.parent or bone.parent.name != parent or _different(matrix, baseline[name]):
            changed[name] = matrix
    return changed


def equipment_changes(armature):
    """SDK 接口。安装位置是独立骨的坐标基，游戏角色的挂点父骨始终不变。"""
    changes = {}
    bones = equipment_bones(armature)
    for name, matrix in changed_equipment(armature).items():
        parent = bones[name].parent
        if parent is None or parent.name not in MOUNTS:
            raise HD2BTError(f"请为 {name} 选择有效的安装位置")
        local = _armature_matrix(parent).inverted() @ matrix
        values = list(_matrix34_values(local))
        if not all(math.isfinite(value) for value in values):
            raise HD2BTError(f"装备挂点 {name} 的位置或旋转无效")
        row = [parent.name, values]
        preset = PRESETS.get(armature.data.get(_PRESET + name, ""))
        if preset and preset["mount"] == parent.name and preset["driver"] != "pistol":
            driver = preset["driver"]
            # 先把挂点换到摆动来源的参考坐标。解算时再乘当帧原生局部变换。
            relative = matrix34(_PLACEMENTS["driver_local"][driver]).inverted() @ local
            row.extend((driver, list(_matrix34_values(relative))))
        changes[name] = row
    return changes


def weapon_edits(armature):
    """工程中只记录改过的装备。保留用户输入的 XYZ 欧拉角，避免拖动时切换角度分支。"""
    data = armature.data
    return data.get(_WEAPON_OFFSETS, {}) if data.get(_ENABLED) else {}


def weapon_values(armature, group, unit):
    return weapon_edits(armature).get(group, {}).get(unit, _ZERO_OFFSET)


def weapon_delta(values):
    if len(values) != 6 or not all(math.isfinite(v) for v in values):
        raise HD2BTError("装备收纳偏移的位置或旋转无效")
    matrix = Euler(values[3:], "XYZ").to_matrix().to_4x4()
    matrix.translation = values[:3]
    return matrix


def set_weapon_offset(armature, group, unit, position, rotation):
    """增量处于挂点局部空间，只作用于这个主体及其附属件，不移动共享骨。"""
    data = armature.data
    if not data.get(_ENABLED) or unit not in MODELS.get(group, {}):
        raise HD2BTError("请启用独立装备挂点并选择对应装备")
    name = GROUPS[group][1]
    if name not in equipment_bones(armature):
        raise HD2BTError(f"当前工作骨架缺少 {name}")
    values = [float(v) for v in (*position, *rotation)]
    delta = weapon_delta(values)
    edits = weapon_edits(armature)
    # 欧拉角绕整圈也视作复位。删除空记录，允许只导出骨骼调整。
    if all(abs(v) < 1e-6 for row in delta - Matrix.Identity(4) for v in row):
        if unit in edits.get(group, {}):
            del edits[group][unit]
            if not edits[group]:
                del edits[group]
            if not edits:
                del data[_WEAPON_OFFSETS]
        delta = Matrix.Identity(4)
    else:
        if _WEAPON_OFFSETS not in data:
            data[_WEAPON_OFFSETS] = {}
        edits = data[_WEAPON_OFFSETS]
        if group not in edits:
            edits[group] = {}
        edits[group][unit] = values
    from .equipment_preview import refresh_weapon_offset
    refresh_weapon_offset(armature, group, unit, delta)


def weapon_offsets(armature):
    """SDK 接口。按真实挂点骨和装备主体的十六进制 Unit ID 输出独立修正。"""
    result = {}
    bones = equipment_bones(armature)
    for group, entries in weapon_edits(armature).items():
        if group not in GROUPS or GROUPS[group][1] not in bones:
            raise HD2BTError(f"装备收纳偏移缺少对应挂点 {group}")
        name = GROUPS[group][1]
        for unit, values in entries.items():
            if unit not in MODELS[group]:
                raise HD2BTError(f"挂点 {name} 没有对应的装备 Unit ID {unit}")
            key = f"{int(unit):016x}"
            result.setdefault(name, {})[key] = list(_matrix34_values(weapon_delta(values)))
    return result


# draw 和动态枚举回调不能写入 Blender 数据。仅在本次会话中记住所选挂点，
# 选中非挂点或离开编辑模式时，继续显示此骨架的最后一次选择。
_view_groups = {}


@bpy.app.handlers.persistent
def clear_view_groups(_unused=None):
    _view_groups.clear()


def active_group(armature):
    data = armature.data
    key = getattr(data, "session_uid", None) or data.as_pointer()
    manual = data.get(_GROUP, "primary")
    group = _view_groups.get(key, manual)
    if armature.mode not in {"EDIT", "POSE"} or not data.get(_ENABLED):
        return group

    bone = equipment_bones(armature).active
    if bone is None or bone.name not in EQUIPMENT_SLOTS:
        return group
    if armature.mode == "EDIT":
        selected = bone.select or bone.select_head or bone.select_tail
    else:
        selected = bone.select if hasattr(bone, "select") else armature.pose.bones[bone.name].select
    if not selected:
        return group

    # 3D 视图只能识别共享骨。保留面板明确选择的遥控器或引爆器，否则默认 PDA。
    if GROUPS[manual][1] == bone.name:
        group = manual
    elif GROUPS[group][1] != bone.name:
        group = next(k for k, (_, name) in GROUPS.items() if name == bone.name)
    _view_groups[key] = group
    return group


def set_active_group(armature, group):
    armature.data[_GROUP] = group
    key = getattr(armature.data, "session_uid", None) or armature.data.as_pointer()
    _view_groups[key] = group


def select_equipment(armature, name, group=""):
    bones = equipment_bones(armature)
    if name not in EQUIPMENT_SLOTS or name not in bones:
        raise HD2BTError(f"当前工作骨架缺少装备挂点 {name}")
    if not group:
        group = next(key for key, (_, node) in GROUPS.items() if node == name)
    if group not in GROUPS or GROUPS[group][1] != name:
        raise HD2BTError("所选装备和挂点不匹配")
    set_active_group(armature, group)
    bone = bones[name]
    bone.hide = False
    if armature.mode == "EDIT":
        for item in bones:
            item.select = item.select_head = item.select_tail = item.name == name
    else:
        # Blender 5.x 把姿态模式的选择状态从 Bone 移到了 PoseBone。
        selectable = bones if hasattr(bone, "select") else armature.pose.bones
        for item in selectable:
            item.select = item.name == name
    bones.active = bone


def reset_equipment(armature, name):
    if name not in changed_equipment(armature):
        raise HD2BTError("该挂点没有需要复位的更改")
    baseline = _STOW if _ORIGINAL in armature.data else _REST
    _apply(armature, {name: [EQUIPMENT_SLOTS[name][1], baseline[name]]})
    armature.data[_PRESET + name] = "vanilla"


def mount_name(armature, name):
    bone = equipment_bones(armature).get(name)
    return bone.parent.name if bone and bone.parent else ""


def set_mount(armature, parent):
    name = GROUPS[active_group(armature)][1]
    if parent == mount_name(armature, name):
        return
    values = _matrix34_values(_armature_matrix(equipment_bones(armature)[name]))
    _apply(armature, {name: [parent, values]})
    armature.data[_PRESET + name] = "manual"


def current_preset(armature, name, changes):
    choice = armature.data.get(_PRESET + name)
    if name not in changes:
        return "manual" if choice == "manual" else "vanilla"
    if choice in PRESETS and PRESETS[choice]["mount"] == mount_name(armature, name):
        return choice
    return "manual"


def apply_preset(armature, key):
    from .equipment_preview import preview_root
    group = active_group(armature)
    name = GROUPS[group][1]
    if key == "vanilla":
        if name in changed_equipment(armature):
            reset_equipment(armature, name)
    elif key != "manual":
        preset = PRESETS[key]
        if preset["slot"] != group or preset["mount"] != mount_name(armature, name):
            raise HD2BTError("该预设不适用于当前装备或安装位置")
        preview = preview_root(armature)
        unit = (preview["hd2bt_unit"] if preview and preview["hd2bt_group"] == group
                else _PLACEMENTS["defaults"][group])
        model = MODELS[group][unit]
        # 预设描述武器原点。扣除该武器自身的收纳偏移后才是挂点骨的目标。
        local = matrix34(preset["model"]) @ matrix34(model["offset"]).inverted()
        parent = equipment_bones(armature)[preset["mount"]]
        target = _armature_matrix(parent) @ local
        _apply(armature, {name: [parent.name, _matrix34_values(target)]})
    armature.data[_PRESET + name] = key
