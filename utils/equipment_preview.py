"""每个工作骨架维护一套预览，可从游戏归档导入或临时吸附工程里的 Mod 装备。"""

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix

from .addon_bridge import companion_module
from .equipment import (GROUPS, MODELS, active_group, equipment_bones, matrix34, set_active_group,
                        weapon_delta, weapon_values)
from .reference import _matrix34_values
from .rigging import _save_context, _restore_context
from .utils import HD2BTError, is_hd2_armature

_PREVIEW = "hd2bt_equipment_preview"
_PICK = "hd2bt_preview_choice_"
_BASE = "hd2bt_native_offset"


def preview_root(armature):
    root = armature.get(_PREVIEW)
    if isinstance(root, bpy.types.Object) and root.parent == armature and root.get(_PREVIEW):
        return root
    return None


def choice(armature):
    group = active_group(armature)
    return MODELS.get(group, {}).get(armature.data.get(_PICK + group, ""))


def choose(armature, unit):
    group = active_group(armature)
    if unit != "NONE" and unit not in MODELS[group]:
        raise HD2BTError("当前装备不属于所选挂点")
    armature.data[_PICK + group] = unit


def _dispose(objects):
    for obj in objects:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if isinstance(mesh, bpy.types.Mesh) and not mesh.users:
            bpy.data.meshes.remove(mesh)


_MOD_TARGETS = "hd2bt_mod_targets"
_MOD_PARTS = "hd2bt_mod_parts"
_MOD_HIDDEN = "hd2bt_mod_hidden"


def _remove_root(root):
    # 原版预览是插件创建的网格，Mod 模型仍属于用户，只移除本次吸附的约束。
    for obj in root.get(_MOD_HIDDEN, {}).values():
        if obj:
            obj.hide_viewport = False
    for obj in root.get(_MOD_TARGETS, {}).values():
        if obj:
            for constraint in list(obj.constraints):
                if constraint.type == "CHILD_OF" and constraint.target == root:
                    obj.constraints.remove(constraint)
    _dispose([obj for obj in root.children if obj.get(_PREVIEW)] + [root])


def clear_preview(armature):
    root = preview_root(armature)
    if _PREVIEW in armature:
        del armature[_PREVIEW]
    if root:
        _remove_root(root)


def toggle_visibility(armature):
    root = preview_root(armature)
    if not root:
        return
    hidden = not root.hide_viewport
    if _MOD_PARTS in root:
        if hidden:
            visible = {k: obj for k, obj in root[_MOD_PARTS].items() if obj and not obj.hide_viewport}
            root[_MOD_HIDDEN] = visible
            for obj in visible.values():
                obj.hide_viewport = True
        else:
            for obj in root.get(_MOD_HIDDEN, {}).values():
                if obj:
                    obj.hide_viewport = False
            if _MOD_HIDDEN in root:
                del root[_MOD_HIDDEN]
    else:
        for part in root.children:
            if part.get(_PREVIEW):
                part.hide_viewport = hidden
    root.hide_viewport = hidden


def _follow(armature, root):
    # Blender 的 BONE 父级在编辑模式仍然使用上次提交的 Pose，且原点在尾端。
    # 临时抵消旧父级，让移动、旋转、改长度都能实时反映在预览上。
    name = root.parent_bone
    bone = armature.data.bones.get(name)
    if not bone:
        return
    correction = Matrix.Translation((0, -bone.length, 0))
    if armature.data.is_editmode:
        edit = armature.data.edit_bones.get(name)
        pose = armature.pose.bones.get(name)
        if edit and pose:
            correction = correction @ pose.matrix.inverted_safe() @ edit.matrix
    if any(abs(v) > 1e-6 for row in root.matrix_parent_inverse - correction for v in row):
        root.matrix_parent_inverse = correction


@persistent
def sync_edit_preview(scene, depsgraph):
    if depsgraph.mode != "VIEWPORT":
        return
    armature = bpy.context.active_object
    if not armature or armature.type != "ARMATURE":
        return
    if armature.mode in {"EDIT", "POSE"} and armature.data.hd2bt_equipment_enabled:
        active_group(armature)
    if _PREVIEW in armature:
        root = preview_root(armature)
        if root:
            _follow(armature, root)


def refresh_weapon_offset(armature, group, unit, delta):
    root = preview_root(armature)
    if (not root or root.get("hd2bt_group") != group or root.get("hd2bt_unit") != unit
            or root.parent_bone != GROUPS[group][1]):
        return
    if _BASE not in root:
        # 老工程的预览没有基准，首次修改前仍带有原生偏移。
        root[_BASE] = _matrix34_values(root.matrix_basis)
    root.matrix_basis = delta @ matrix34(root[_BASE])


def _mount_root(context, armature, group, item, offset):
    label, name = GROUPS[group]
    if name not in equipment_bones(armature):
        raise HD2BTError(f"当前骨架缺少 {name}")
    root = bpy.data.objects.new(f"挂点预览 · {label} · {item['label']}", None)
    try:
        context.scene.collection.objects.link(root)
        root.empty_display_size = 0.015
        root["hd2bt_unit"] = item["unit"]
        root["hd2bt_group"] = group
        root[_PREVIEW] = True
        root.hide_render = root.hide_select = True
        root.parent = armature
        root.parent_type = "BONE"
        root.parent_bone = name
        # 只吸附弹匣等单独部件时，基准已经包含它相对主体的安装变换。
        root[_BASE] = _matrix34_values(offset)
        root.matrix_basis = weapon_delta(weapon_values(armature, group, item["unit"])) @ offset
        _follow(armature, root)
        return root
    except Exception:
        bpy.data.objects.remove(root, do_unlink=True)
        raise


def _unit_id(obj):
    # SDK 在网格对象上保存十进制字符串。64 位 ID 经过浮点转换会丢失精度。
    for key in ("Z_ObjectID", "UnitID", "unit_id", "Unit ID", "unit id"):
        value = obj.get(key)
        if isinstance(value, (str, int)):
            text = str(value).strip()
            try:
                return str(int(text, 16 if text.lower().startswith("0x") else 10))
            except ValueError:
                continue
    return None


_MAIN_UNITS = {unit: (group, item) for group, rows in MODELS.items() for unit, item in rows.items()}


def _resolve_unit(unit):
    if unit in _MAIN_UNITS:
        group, item = _MAIN_UNITS[unit]
        return group, item, matrix34(item["offset"])

    # 弹匣等部件可能由多把武器共用，或同一把武器有多个安装位置。
    matches = [(group, item) for group, item in _MAIN_UNITS.values() if unit in item.get("extras", ())]
    if not matches:
        raise HD2BTError(f"装备目录中没有 Unit ID {unit}，请选中装备主体网格")
    group, item = matches[0]
    if len(matches) != 1 or any(part["unit"] == unit for part in item.get("extra_instances", ())):
        raise HD2BTError("该部件对应多个收纳位置，请选中装备主体网格")
    offset = matrix34(item["offset"])
    local = item.get("extra_offsets", {}).get(unit)
    return group, item, offset @ matrix34(local) if local else offset


def can_snap(context, armature):
    obj = context.active_object
    if not obj or obj == armature or not obj.select_get() or obj.get(_PREVIEW):
        return False
    if obj.type == "MESH":
        return _unit_id(obj) is not None
    if obj.type == "ARMATURE" and not is_hd2_armature(obj):
        return any(mesh.type == "MESH" and _weapon_rig(mesh) == obj and _unit_id(mesh)
                   for mesh in context.scene.objects)
    return False


def _weapon_rig(mesh):
    rig = mesh.find_armature()
    if not rig and mesh.parent and mesh.parent.type == "ARMATURE":
        rig = mesh.parent
    return rig


def _mod_parts(context):
    active = context.active_object
    rig = active if active.type == "ARMATURE" else _weapon_rig(active)
    if is_hd2_armature(rig):
        raise HD2BTError("该模型已绑定潜兵骨架，请选择独立的装备模型")
    if rig:
        meshes = [obj for obj in context.scene.objects if obj.type == "MESH"
                  and not obj.get(_PREVIEW) and _weapon_rig(obj) == rig]
    else:
        meshes = [obj for obj in context.selected_objects if obj.type == "MESH"
                  and not obj.get(_PREVIEW) and not _weapon_rig(obj)]

    if active == rig:
        # 不使用 BonesID。不同型号可以共用同一套武器骨骼。
        units = {_unit_id(obj) for obj in meshes} - {None}
        candidates = units.intersection(_MAIN_UNITS) or units
        if len(candidates) != 1:
            raise HD2BTError("无法从武器骨架确定唯一装备，请选中带 Unit ID 的网格")
        unit = next(iter(candidates))
    else:
        unit = _unit_id(active)
    group, item, offset = _resolve_unit(unit)
    parts = [obj for obj in meshes if _unit_id(obj) == unit]
    if not parts:
        raise HD2BTError("未找到该装备的网格")

    # 仅移动专用武器骨架。共用骨架时让其他装备留在原位。
    moving = set(parts)
    if rig and len(meshes) == len(parts) and all(child in moving for child in rig.children_recursive):
        moving.add(rig)
    targets = [obj for obj in moving if obj.parent not in moving]
    if any(obj.library and not obj.override_library for obj in moving):
        raise HD2BTError("请先将链接的装备模型转为本地可编辑对象")
    return group, item, offset, rig, parts, targets


def snap_mod(context, armature):
    group, item, offset, rig, parts, targets = _mod_parts(context)
    parent = armature.parent
    while parent:
        if parent in targets:
            raise HD2BTError("工作骨架已经是该模型的子级，无法建立循环挂接")
        parent = parent.parent
    previous = preview_root(armature)
    for obj in targets:
        for constraint in obj.constraints:
            if constraint.type != "CHILD_OF" or not constraint.target:
                continue
            other = constraint.target
            if _MOD_TARGETS not in other:
                continue
            if (other != previous or other["hd2bt_unit"] != item["unit"]
                    or set(other[_MOD_PARTS].values()) != set(parts)):
                raise HD2BTError("此模型已吸附，请先在原工作骨架上清除预览")
            if other.hide_viewport:
                toggle_visibility(armature)
            set_active_group(armature, group)
            choose(armature, item["unit"])
            return group, item

    # 只抵消原点和朝向，保留模型缩放。独立 SDK 网格本身带有部件局部变换。
    if rig:
        reference = rig.matrix_world.normalized()
    elif "MeshInfoIndex" in context.active_object:
        parent = context.active_object.parent
        reference = parent.matrix_world.normalized() if parent else Matrix.Identity(4)
    else:
        reference = context.active_object.matrix_world.normalized()
    try:
        inverse = reference.inverted()
    except ValueError:
        raise HD2BTError("装备缩放为零，无法计算挂点变换") from None

    root = _mount_root(context, armature, group, item, offset)
    try:
        root[_MOD_TARGETS] = {str(i): obj for i, obj in enumerate(targets)}
        root[_MOD_PARTS] = {str(i): obj for i, obj in enumerate(parts)}
        for obj in targets:
            constraint = obj.constraints.new("CHILD_OF")
            constraint.target = root
            constraint.name = "HD2 · 独立装备挂点"
            constraint.inverse_matrix = inverse
        clear_preview(armature)
        armature[_PREVIEW] = root
        set_active_group(armature, group)
        choose(armature, item["unit"])
    except Exception:
        _remove_root(root)
        raise
    context.view_layer.update()
    return group, item


def import_preview(context, armature):
    group = active_group(armature)
    item = choice(armature)
    if not item:
        clear_preview(armature)
        return
    sdk = companion_module("SDK", "hd2_system.ias_pure.equipment_preview",
                           context=context, error_type=HD2BTError)
    state = _save_context()
    created = []
    try:
        if armature.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        root = _mount_root(context, armature, group, item, matrix34(item["offset"]))
        created.append(root)
        units = [(item["unit"], None)]
        units.extend((unit, item.get("extra_offsets", {}).get(unit)) for unit in item.get("extras", []))
        units.extend((extra["unit"], extra["offset"]) for extra in item.get("extra_instances", []))
        for unit, extra in units:
            parts = sdk.import_equipment_preview(context, item["archive"], unit)
            if not parts:
                raise HD2BTError(f"{item['label']} 没有可用的预览网格")
            created.extend(parts)
            adjust = matrix34(extra) if extra else Matrix.Identity(4)
            for part in parts:
                local = adjust @ part.matrix_world
                part.parent = root
                part.matrix_parent_inverse = Matrix.Identity(4)
                part.matrix_basis = local
        for obj in created:
            obj[_PREVIEW] = True
            obj.hide_render = True
            obj.hide_select = True
            obj.select_set(False)
        # 新模型全部读取成功后再删除旧模型。归档错误时保留原预览。
        clear_preview(armature)
        armature[_PREVIEW] = root
    except Exception:
        _dispose(reversed(created))
        raise
    finally:
        _restore_context(state)
    context.view_layer.update()
