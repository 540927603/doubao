# -*- coding: utf-8 -*-
"""剪映草稿直写(2026-11-18, 竞品协议适配): 分镜成品视频 → 剪映专业版可直接打开的草稿。

纯本地直写, 不经服务器/不耗算力(与视频拼接同范式)。核心协议复刻竞品
JingpinAI StoryboardWorkbenchView 导出实现(draft_content/draft_meta_info/
key_value 三层文件 + root_meta_info 注册), 逐字段对齐:

- draft_content.json: canvas_config/config/materials/tracks/…, new_version
  '110.0.0', version 360000, fps 30;
- 视频轨: 每镜一个 segment, source_timerange.start 掐头 0.3s(300000us, 竞品
  同款 —— 豆包产出视频开头偶发残帧), target_timerange 顺序累计;
- 音频轨: 可选(tts 落地后接), 片段对齐到所属镜头起点;
- key_value.json: material_id → 素材库索引(竞品 _g 全字段);
- draft_meta_info.json: draft_id 'draft_<ts>_<rand>' + draft_materials 六段
  type 分组(0/1/2/3/6/7);
- root_meta_info.json: 草稿根目录 all_draft_store 头插注册, 剪映重启可见。

草稿根目录探测(Windows): %LOCALAPPDATA%\\JianyingPro|剪映专业版|CapCut\\
User Data\\Projects\\com.lveditor.draft, 允许用户自选目录覆盖。
"""
import json
import os
import re
import random
import shutil
import time
import uuid

from . import paths

# 竞品同款: 每段掐头 0.3s(微秒)
HEAD_TRIM_US = 300000
# 剪映草稿版本常量(竞品同款)
NEW_VERSION = '110.0.0'
DRAFT_VERSION = 360000

_WINDOWS_ROOTS = (
    ('JianyingPro', '剪映专业版'),
    ('JianyingPro', '剪映'),
    ('CapCut', '剪映国际版'),
)


def _uid() -> str:
    """竞品 Wt: UUID v4 大写(段内 x/y 规则)。"""
    return str(uuid.uuid4()).upper()


def _uid_lower() -> str:
    return str(uuid.uuid4())


def _platform_app() -> dict:
    """竞品 yg: platform/last_modified_platform 空壳。"""
    return {'app_id': 0, 'app_source': '', 'app_version': '', 'device_id': '',
            'hard_disk_id': '', 'mac_address': '', 'os': '', 'os_version': ''}


def _empty_material_collections() -> dict:
    """竞品 Jy: materials 全键空集(剪映按键取数, 缺键可能白屏)。"""
    keys = ['ai_translates', 'audio_balances', 'audio_effects', 'audio_fades',
            'audio_pannings', 'audio_pitch_shifts', 'audio_track_indexes',
            'audios', 'beats', 'canvases', 'chromas', 'color_curves',
            'common_mask', 'digital_human_model_dressing', 'digital_humans',
            'drafts', 'effects', 'flowers', 'green_screens', 'handwrites',
            'hsl', 'hsl_curves', 'images', 'log_color_wheels', 'loudnesses',
            'manual_beautys', 'manual_deformations', 'masks',
            'material_animations', 'material_colors', 'multi_language_refs',
            'placeholder_infos', 'placeholders', 'plugin_effects',
            'primary_color_wheels', 'realtime_denoises', 'shapes',
            'smart_crops', 'smart_relights', 'sound_channel_mappings',
            'speeds', 'stickers', 'tail_leaders', 'text_templates', 'texts',
            'time_marks', 'transitions', 'video_effects', 'video_radius',
            'video_shadows', 'video_strokes', 'video_trackings', 'videos',
            'vocal_beautifys', 'vocal_separations']
    return {k: [] for k in keys}


def _kv_entry(material_id: str, material_name: str) -> dict:
    """竞品 _g: key_value.json 素材库索引全字段。"""
    return {
        'commerce_template_cate': '', 'commerce_template_pay_status': '',
        'commerce_template_pay_type': '', 'douyin_music_is_avaliable': False,
        'enter_from': '', 'filter_category': '', 'filter_detail': '',
        'is_brand': 0, 'is_favorite': False, 'is_from_artist_shop': 0,
        'is_limited': False, 'is_similar_music': False, 'is_vip': '0',
        'keywordSource': '', 'materialCategory': 'media',
        'materialId': str(material_id or ''), 'materialName': material_name,
        'materialSubcategory': 'local', 'materialSubcategoryId': '',
        'materialThirdcategory': '导入', 'materialThirdcategoryId': '',
        'material_copyright': '', 'material_is_purchased': '',
        'music_source': '', 'original_song_id': '', 'original_song_name': '',
        'pgc_id': '', 'pgc_name': '', 'previewed': 0,
        'previewed_before_added': 0, 'rank': '0', 'rec_id': '',
        'requestId': '', 'role': '', 'searchId': '', 'searchKeyword': '',
        'special_effect_loading_type': '', 'team_id': '',
        'template_author_id': '', 'template_drafts_price': 0,
        'template_duration': 0, 'template_fragment_cnt': 0,
        'template_need_purcahse': True, 'template_pay_type': '',
        'template_type': '', 'template_use_cnt': 0,
        'textTemplateVersion': '',
    }


def _mat_entry(material_id: str, file_path: str, file_name: str,
               duration_us: int, media_type: str, width: int, height: int,
               now_us: int) -> dict:
    """竞品 bg: draft_materials value 行。"""
    t = max(0, int(now_us // 1000000))
    dur = max(0, int(duration_us or 0))
    return {
        'create_time': t, 'duration': dur, 'extra_info': file_name,
        'file_Path': file_path, 'height': height if media_type == 'video' else 0,
        'id': material_id, 'import_time': t,
        'import_time_ms': int(now_us // 1000), 'item_source': 1, 'md5': '',
        'metetype': media_type,
        'roughcut_time_range': {'duration': dur, 'start': 0},
        'sub_time_range': {'duration': -1, 'start': -1}, 'type': 0,
        'width': width if media_type == 'video' else 0,
    }


def _mat_groups(entries: list) -> list:
    """竞品 Yy: draft_materials 六段 type 分组。"""
    return [{'type': t, 'value': entries if t == 0 else []}
            for t in (0, 1, 2, 3, 6, 7)]


def _speed(uid: str, speed: float = 1) -> dict:
    return {'curve_speed': None, 'id': uid, 'mode': 0, 'speed': speed,
            'type': 'speed'}


def _channel(uid: str) -> dict:
    return {'audio_channel_mapping': 0, 'id': uid, 'is_config_open': False,
            'type': ''}


def _vocal_sep(uid: str) -> dict:
    return {'choice': 0, 'id': uid, 'production_path': '', 'time_range': None,
            'type': 'vocal_separation'}


def _canvas(uid: str) -> dict:
    return {'album_image': '', 'blur': 0, 'color': '', 'id': uid, 'image': '',
            'image_id': '', 'image_name': '', 'source_platform': 0,
            'team_id': '', 'type': 'canvas_color'}


def _beats(uid: str) -> dict:
    return {'ai_beats': {'beat_speed_infos': [], 'beats_path': '',
                         'beats_url': '', 'melody_path': '',
                         'melody_percents': [0], 'melody_url': ''},
            'enable_ai_beats': False, 'gear': 404, 'gear_count': 0, 'id': uid,
            'mode': 404, 'type': 'beats', 'user_beats': [],
            'user_delete_ai_beats': None}


def _segment_base() -> dict:
    """竞品 Ig: segment 通用底座。"""
    return {
        'caption_info': None, 'cartoon': False, 'common_keyframes': [],
        'enable_color_correct_adjust': False, 'enable_color_curves': True,
        'enable_color_match_adjust': False, 'enable_color_wheels': True,
        'enable_smart_color_adjust': False, 'group_id': '',
        'intensifies_audio': False, 'is_placeholder': False,
        'is_tone_modify': False, 'keyframe_refs': [], 'last_nonzero_volume': 1,
        'render_index': 0,
        'responsive_layout': {'enable': False, 'horizontal_pos_layout': 0,
                              'size_layout': 0, 'target_follow': '',
                              'vertical_pos_layout': 0},
        'reverse': False, 'template_id': '', 'template_scene': 'default',
        'track_attribute': 0, 'track_render_index': 0,
    }


def _video_material(material_id: str, local_material_id: str, path: str,
                    name: str, duration_us: int, width: int,
                    height: int) -> dict:
    """竞品视频素材(materials.videos 行)全字段。"""
    return {
        'aigc_type': 'none', 'audio_fade': None, 'cartoon_path': '',
        'category_id': '', 'category_name': 'local', 'check_flag': 63487,
        'crop': {'lower_left_x': 0, 'lower_left_y': 1, 'lower_right_x': 1,
                 'lower_right_y': 1, 'upper_left_x': 0, 'upper_left_y': 0,
                 'upper_right_x': 1, 'upper_right_y': 0},
        'crop_ratio': 'free', 'crop_scale': 1, 'duration': duration_us,
        'extra_type_option': 0, 'formula_id': '', 'freeze': None,
        'has_audio': True, 'height': height, 'id': material_id,
        'intensifies_audio_path': '', 'intensifies_path': '',
        'is_ai_generate_content': False, 'is_copyright': False,
        'is_text_edit_overdub': False, 'is_unified_beauty_mode': False,
        'local_id': '', 'local_material_id': local_material_id,
        'material_id': '', 'material_name': name, 'material_url': '',
        'matting': {'flag': 0, 'has_use_quick_brush': False,
                    'has_use_quick_eraser': False, 'interactiveTime': [],
                    'path': '', 'strokes': []},
        'media_path': '', 'object_locked': None, 'origin_material_id': '',
        'path': path.replace('\\', '/'), 'picture_from': 'none',
        'picture_set_category_id': '', 'picture_set_category_name': '',
        'request_id': '', 'reverse_intensifies_path': '',
        'reverse_path': '', 'smart_motion': None, 'source': 0,
        'source_platform': 0,
        'stable': {'matrix_path': '', 'stable_level': 0,
                   'time_range': {'duration': 0, 'start': 0}},
        'team_id': '', 'type': 'video',
        'video_algorithm': {'algorithms': [], 'complement_frame_config': None,
                            'deflicker': None, 'gameplay_configs': [],
                            'motion_blur_config': None,
                            'noise_reduction': None, 'path': '',
                            'quality_enhance': None, 'time_range': None},
        'width': width,
    }


def _video_segment(segment_id: str, material_id: str, duration_us: int,
                   start_us: int, target_us: int, extra_refs: list) -> dict:
    """竞品视频 segment(extra_material_refs 挂 speed/canvas/声道/人声分离)。"""
    seg = _segment_base()
    seg.update({
        'id': segment_id, 'material_id': material_id,
        'clip': {'alpha': 1, 'flip': {'horizontal': False, 'vertical': False},
                 'rotation': 0, 'scale': {'x': 1, 'y': 1},
                 'transform': {'x': 0, 'y': 0}},
        'source_timerange': {'duration': duration_us, 'start': start_us},
        'target_timerange': {'duration': duration_us, 'start': target_us},
        'hdr_settings': {'intensity': 1, 'mode': 1, 'nits': 1000},
        'speed': 1, 'volume': 1, 'visible': True,
        'extra_material_refs': extra_refs,
        'enable_adjust': True, 'enable_lut': False,
        'uniform_scale': {'on': True, 'value': 1},
    })
    return seg


def _audio_material(material_id: str, local_material_id: str, music_id: str,
                    path: str, name: str, duration_us: int) -> dict:
    """竞品音频素材(type extract_music, 本地 wav)。"""
    return {
        'app_id': 0, 'category_id': '', 'category_name': 'local',
        'check_flag': 1, 'copyright_limit_type': 'none',
        'duration': duration_us, 'effect_id': '', 'formula_id': '',
        'id': material_id, 'intensifies_path': '', 'is_ai_clone_tone': False,
        'is_text_edit_overdub': False, 'is_ugc': False,
        'local_material_id': local_material_id, 'music_id': music_id,
        'name': name, 'path': path.replace('\\', '/'), 'query': '',
        'request_id': '', 'resource_id': '', 'search_id': '',
        'source_from': '', 'source_platform': 0, 'team_id': '',
        'text_id': '', 'tone_category_id': '', 'tone_category_name': '',
        'tone_effect_id': '', 'tone_effect_name': '', 'tone_platform': '',
        'tone_second_category_id': '', 'tone_second_category_name': '',
        'tone_speaker': '', 'tone_type': '', 'type': 'extract_music',
        'video_id': '', 'wave_points': [],
    }


def _audio_segment(segment_id: str, material_id: str, speed: float,
                   source_duration: int, source_start: int,
                   target_duration: int, target_start: int,
                   extra_refs: list) -> dict:
    seg = _segment_base()
    seg.update({
        'id': segment_id, 'material_id': material_id, 'clip': None,
        'source_timerange': {'duration': source_duration, 'start': source_start},
        'target_timerange': {'duration': target_duration, 'start': target_start},
        'hdr_settings': None, 'speed': speed, 'volume': 1, 'visible': True,
        'extra_material_refs': extra_refs,
        'enable_adjust': False, 'enable_lut': False, 'uniform_scale': None,
    })
    return seg


def _draft_meta_groups(entries: list) -> list:
    """draft_meta_info.draft_materials(竞品同款五段, 类型 0/1/2/3/6)。"""
    return [{'type': t, 'value': entries if t == 0 else []}
            for t in (0, 1, 2, 3, 6)]


def _srt_us(h: str, mi: str, s: str, ms: str) -> int:
    return ((int(h) * 3600 + int(mi) * 60 + int(s)) * 1000
            + int(ms.ljust(3, '0')[:3])) * 1000


_SRT_TIME_RE = re.compile(
    r'(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*'
    r'(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})')


def parse_srt(srt_path: str) -> list:
    """SRT → [{start_us, dur_us, text}]; 容错解析(序号行/多行文本/BOM)。"""
    entries = []
    try:
        with open(srt_path, 'r', encoding='utf-8-sig', errors='ignore') as f:
            raw = f.read()
    except OSError:
        return entries
    raw = raw.replace('\r\n', '\n').replace('\r', '\n')
    for block in re.split(r'\n\s*\n', raw):
        lines = [ln for ln in block.strip().split('\n') if ln.strip()]
        if not lines:
            continue
        m, ti = None, 0
        for i, ln in enumerate(lines):
            m = _SRT_TIME_RE.match(ln.strip())
            if m:
                ti = i
                break
        if not m:
            continue
        start = _srt_us(m.group(1), m.group(2), m.group(3), m.group(4))
        end = _srt_us(m.group(5), m.group(6), m.group(7), m.group(8))
        text = '\n'.join(ln.strip() for ln in lines[ti + 1:]).strip()
        if end <= start or not text:
            continue
        entries.append({'start_us': start, 'dur_us': end - start, 'text': text})
    return entries


def _text_material(material_id: str, text: str) -> dict:
    """pyJianYingDraft 同款 text 素材(subtitle 型, 白字黑描边居中)。"""
    content = json.dumps({
        'styles': [{
            'fill': {'alpha': 1.0,
                     'content': {'render_type': 'solid',
                                 'solid': {'alpha': 1.0,
                                           'color': [1.0, 1.0, 1.0]}}},
            'range': [0, len(text)], 'size': 8.0,
            'bold': False, 'italic': False, 'underline': False,
            'strokes': [{'content': {'solid': {'alpha': 1.0,
                                               'color': [0.0, 0.0, 0.0]}},
                         'width': 0.08}],
        }],
        'text': text,
    }, ensure_ascii=False)
    return {'id': material_id, 'content': content, 'typesetting': 0,
            'alignment': 1, 'letter_spacing': 0.0, 'line_spacing': 0.02,
            'line_feed': 1, 'line_max_width': 0.82,
            'force_apply_line_max_width': False, 'check_flag': 15,
            'type': 'subtitle', 'global_alpha': 1.0}


def _text_segment(segment_id: str, material_id: str, start_us: int,
                  dur_us: int, extra_refs: list) -> dict:
    """pyJianYingDraft TextSegment 同款(source_timerange=None, 无素材位移)。"""
    seg = _segment_base()
    seg.update({
        'id': segment_id, 'material_id': material_id,
        'clip': {'alpha': 1, 'flip': {'horizontal': False, 'vertical': False},
                 'rotation': 0, 'scale': {'x': 1, 'y': 1},
                 'transform': {'x': 0, 'y': 0}},
        'source_timerange': None,
        'target_timerange': {'duration': dur_us, 'start': start_us},
        'hdr_settings': None, 'speed': 1.0, 'volume': 1.0, 'visible': True,
        'extra_material_refs': extra_refs,
        'enable_adjust': True, 'enable_lut': True,
        'uniform_scale': {'on': True, 'value': 1.0},
    })
    return seg


def sanitize_name(name: str) -> str:
    """草稿目录名: 非法字符替换为下划线 + 挡 Windows 保留设备名(2026-12-03)。"""
    return paths.win_safe_name(name, default='未命名作品')


def resolve_draft_root(custom_root: str = '') -> dict:
    """探测剪映草稿根目录。custom_root 非空且存在时优先。

    返回 {path, candidates, platform}; path 为空表示未找到(需用户自选)。
    """
    import sys
    platform = sys.platform
    candidates = []
    if custom_root and os.path.isdir(custom_root):
        return {'path': os.path.normpath(custom_root),
                'candidates': [custom_root], 'platform': platform,
                'source': 'custom'}
    local = os.environ.get('LOCALAPPDATA') or ''
    if not local and platform == 'win32':
        local = os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    if local:
        for app, _cn in _WINDOWS_ROOTS:
            candidates.append(os.path.join(local, app, 'User Data',
                                           'Projects', 'com.lveditor.draft'))
    for home_cn in ('剪映专业版', 'JianyingPro', 'CapCut'):
        candidates.append(os.path.join(os.path.expanduser('~'), home_cn,
                                       'User Data', 'Projects',
                                       'com.lveditor.draft'))
    for p in candidates:
        if os.path.isdir(p):
            return {'path': os.path.normpath(p), 'candidates': candidates,
                    'platform': platform, 'source': 'auto'}
    # 未找到: 给出首选候选(让 UI 提示用户自选或安装剪映)
    return {'path': '', 'candidates': candidates, 'platform': platform,
            'source': 'none'}


def _unique_folder(root: str, name: str) -> str:
    """同名草稿不覆盖(竞品是 rmdir 重写, 我们改成自动加序号, 防误删历史)。"""
    base = os.path.join(root, name)
    if not os.path.exists(base):
        return base
    for i in range(2, 999):
        cand = '%s(%d)' % (base, i)
        if not os.path.exists(cand):
            return cand
    return '%s_%d' % (base, int(time.time()))


def _register_root_meta(root: str, draft_folder: str, draft_id: str,
                        name: str, duration_us: int, now_us: int,
                        cover_abs: str = '') -> None:
    """root_meta_info.json all_draft_store 头插注册(去重同 id/同路径)。"""
    meta_path = os.path.join(root, 'root_meta_info.json')
    meta = {}
    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = json.load(f) or {}
    except Exception:  # noqa: BLE001 首次导出/损坏文件 → 重建
        meta = {}
    norm_folder = draft_folder.replace('\\', '/')
    folder_size = 0
    for dp, _dn, fns in os.walk(draft_folder):
        for fn in fns:
            try:
                folder_size += os.path.getsize(os.path.join(dp, fn))
            except OSError:  # noqa: PERF203 单文件消失不影响注册
                pass
    entry = {
        'cloud_draft_cover': False, 'cloud_draft_sync': False,
        'draft_cloud_last_action_download': False,
        'draft_cloud_purchase_info': '', 'draft_cloud_template_id': '',
        'draft_cloud_tutorial_info': '',
        'draft_cloud_videocut_purchase_info': '',
        'draft_cover': cover_abs.replace('\\', '/') if cover_abs else '',
        'draft_fold_path': norm_folder, 'draft_id': draft_id,
        'draft_is_ai_shorts': False, 'draft_is_cloud_temp_draft': False,
        'draft_is_invisible': False, 'draft_is_web_article_video': False,
        'draft_json_file': os.path.join(draft_folder,
                                        'draft_content.json').replace('\\', '/'),
        'draft_name': name, 'draft_new_version': '',
        'draft_root_path': root.replace('\\', '/'),
        'draft_timeline_materials_size': folder_size, 'draft_type': '',
        'draft_web_article_video_enter_from': '',
        'streaming_edit_draft_ready': True,
        'tm_draft_cloud_completed': '', 'tm_draft_cloud_entry_id': -1,
        'tm_draft_cloud_modified': 0, 'tm_draft_cloud_parent_entry_id': -1,
        'tm_draft_cloud_space_id': -1, 'tm_draft_cloud_user_id': -1,
        'tm_draft_create': int(now_us), 'tm_draft_modified': int(now_us),
        'tm_draft_removed': 0, 'tm_duration': int(duration_us),
    }
    store = meta.get('all_draft_store') if isinstance(meta.get('all_draft_store'),
                                                      list) else []
    store = [e for e in store
             if str(e.get('draft_id') or '') != draft_id
             and os.path.normpath(str(e.get('draft_fold_path') or '')) != os.path.normpath(draft_folder)]
    meta['all_draft_store'] = [entry] + store
    meta.setdefault('draft_ids', 0)
    meta.setdefault('root_path', root.replace('\\', '/'))
    os.makedirs(root, exist_ok=True)
    with open(meta_path, 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False)


class DraftExportError(Exception):
    """导出失败(带用户可读信息)。"""


def probe_duration(ffprobe: str, path: str) -> int:
    """ffprobe 读时长(微秒)。失败抛 DraftExportError。"""
    import subprocess
    if not os.path.isfile(path):
        raise DraftExportError('分镜视频不存在: %s' % os.path.basename(path))
    try:
        p = subprocess.Popen(
            [ffprobe, '-v', 'error', '-print_format', 'json',
             '-show_entries', 'format=duration', path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=(0x08000000 if os.name == 'nt' else 0))
    except OSError as e:
        raise DraftExportError('无法启动 ffprobe: %s' % e)
    try:
        out, err = p.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise DraftExportError('读取视频时长超时: %s' % os.path.basename(path))
    if p.returncode != 0:
        raise DraftExportError('无法解析视频(文件损坏): %s %s'
                               % (os.path.basename(path),
                                  (err or b'').decode('utf-8', 'ignore')[:120].strip()))
    try:
        dur = float(json.loads(out.decode('utf-8', 'ignore'))
                    ['format']['duration'])
    except Exception:  # noqa: BLE001
        raise DraftExportError('视频时长无效: %s' % os.path.basename(path))
    return int(round(dur * 1000000))


def export_draft(shots: list, project_title: str, draft_root: str,
                 ratio: str = '9:16', audio_clips: dict = None,
                 ffprobe: str = '', log=None, head_trim: bool = True,
                 subtitle_clips: list = None) -> dict:
    """分镜成品 → 剪映草稿。全程本地文件操作。

    shots: [{shot_id, shot_no, video_path, duration_us?}] 顺序即时间线顺序;
    audio_clips: {shot_id: [{path, duration_us, source_duration_us,
                             start_us, speed?}]} 可选(对齐该镜起点);
    head_trim: 是否掐头 0.3s(分镜成品 True; 源视频直出字幕草稿 False 防对轴偏移);
    subtitle_clips: [{text, start_us, dur_us}] 可选(按时间线绝对位置铺文本轨);
    返回 {ok, draft_path, draft_name, video_count, audio_count, duration_us,
          skipped[], msg}。
    """
    def _log(msg):
        if log:
            try:
                log(msg)
            except Exception:  # noqa: BLE001 日志失败不影响导出
                pass

    title = sanitize_name(project_title)
    shots = [s for s in (shots or []) if str(s.get('video_path') or '').strip()]
    if not shots:
        return {'ok': False,
                'msg': '当前没有已生成视频的分镜可导出(请先完成逐镜视频生成)'}
    if not draft_root or not os.path.isdir(draft_root):
        return {'ok': False, 'msg': '剪映草稿目录不存在, 请在导出设置中选择目录'}
    if not ffprobe or not os.path.isfile(ffprobe):
        raise DraftExportError('客户端未内置 ffprobe 组件, 请更新客户端后再导出')

    # 竖屏 1080x1920 / 横屏 1920x1080(竞品同款)
    portrait = str(ratio or '9:16').strip().startswith('9')
    width, height = (1080, 1920) if portrait else (1920, 1080)

    draft_folder = _unique_folder(draft_root, title)
    video_dir = os.path.join(draft_folder, 'video')
    audio_dir = os.path.join(draft_folder, 'audio')
    os.makedirs(video_dir, exist_ok=True)
    os.makedirs(audio_dir, exist_ok=True)
    try:
        return _export_into(shots, draft_folder, draft_root, video_dir,
                            audio_dir, title, ratio, width, height,
                            audio_clips, ffprobe, _log, head_trim,
                            subtitle_clips)
    except Exception:  # noqa: BLE001 失败清掉半成品草稿目录, 不留垃圾
        shutil.rmtree(draft_folder, ignore_errors=True)
        raise


def _export_into(shots: list, draft_folder: str, draft_root: str,
                 video_dir: str, audio_dir: str, title: str, ratio: str,
                 width: int, height: int, audio_clips: dict,
                 ffprobe: str, _log, head_trim: bool = True,
                 subtitle_clips: list = None) -> dict:

    now_us = int(time.time() * 1e6)
    kv_map = {}        # key_value.json: material_id → 索引
    mat_entries = []   # draft_materials value 行
    video_mats, video_segs = [], []
    audio_mats, audio_segs = [], []
    text_mats, text_segs = [], []
    speeds, channels, canvases, beats, vocals = [], [], [], [], []
    order = []
    cursor = 0  # 目标时间线游标(微秒)
    audio_count = 0
    trim = HEAD_TRIM_US if head_trim else 0

    for idx, shot in enumerate(shots):
        src = str(shot.get('video_path') or '').strip()
        base = os.path.basename(src) or ('video_%d.mp4' % (idx + 1))
        dst_name = '%03d_%s' % (idx + 1, base)
        dst = os.path.join(video_dir, dst_name)
        _log('copy %d/%d: %s' % (idx + 1, len(shots), base))
        try:
            shutil.copyfile(src, dst)
        except OSError as e:
            raise DraftExportError('复制分镜 %s 视频失败: %s'
                                   % (shot.get('shot_no') or idx + 1, e))
        dur = int(shot.get('duration_us') or 0)
        if dur <= 0:
            dur = probe_duration(ffprobe, dst)
        if dur <= 0:
            raise DraftExportError('分镜 %s 视频时长无效: %s'
                                   % (shot.get('shot_no') or idx + 1, base))
        seg_dur = dur - trim if dur > trim else dur
        mat_id, local_id = _uid(), _uid_lower()
        seg_id = _uid()
        sp_id, cv_id, ch_id, vo_id = _uid(), _uid(), _uid(), _uid()
        dst_norm = dst.replace('\\', '/')
        speeds.append(_speed(sp_id))
        canvases.append(_canvas(cv_id))
        channels.append(_channel(ch_id))
        vocals.append(_vocal_sep(vo_id))
        video_mats.append(_video_material(mat_id, local_id, dst_norm,
                                          dst_name, dur, width, height))
        video_segs.append(_video_segment(seg_id, mat_id, seg_dur,
                                         trim, cursor,
                                         [sp_id, cv_id, ch_id, vo_id]))
        kv_map[mat_id] = _kv_entry(mat_id, dst_name)
        mat_entries.append(_mat_entry(local_id, dst_norm, dst_name, dur,
                                      'video', width, height, now_us))
        shot_start = cursor
        cursor += seg_dur
        order.append({'shot_id': shot.get('shot_id'),
                      'shot_no': shot.get('shot_no'),
                      'source': src, 'copied': dst_norm,
                      'duration_us': seg_dur, 'start_us': shot_start})

        # 可选音频(台词 TTS)对齐该镜起点 —— 竞品口径:
        # Lr=音频相对镜头起点偏移, Ja=视频掐头(head_trim 时 0.3s);
        # fi=max(0,Lr-Ja) 音频目标左移补偿视频掐头; Tr=max(0,Ja-Lr) 音频源跳过头部;
        # 目标时长 ac=min(za-Tr, vf) 且裁到镜头终点内。
        for clip in ((audio_clips or {}).get(str(shot.get('shot_id'))) or []):
            apath = str(clip.get('path') or '').strip()
            if not apath or not os.path.isfile(apath):
                continue
            adur = int(clip.get('duration_us') or 0)
            if adur <= 0:
                try:
                    adur = probe_duration(ffprobe, apath)
                except DraftExportError:
                    continue
            speed = float(clip.get('speed') or 1) or 1.0
            lr = max(0, int(clip.get('start_us') or 0))
            za = max(1, int(clip.get('target_duration_us') or adur))
            fi = max(0, lr - trim)
            tr = max(0, trim - lr)
            vf = dur - fi
            ac = max(0, min(za - tr, vf)) if vf > 0 else max(0, za - tr)
            if ac <= 0:
                continue
            audio_count += 1
            abase = os.path.basename(apath)
            adst_name = '%03d_%s' % (audio_count, abase)
            adst = os.path.join(audio_dir, adst_name)
            shutil.copyfile(apath, adst)
            adst_norm = adst.replace('\\', '/')
            amat_id, alocal_id, amusic_id = _uid(), _uid_lower(), _uid_lower()
            aseg_id = _uid()
            asp_id, acv_id, ach_id, avo_id = _uid(), _uid(), _uid(), _uid()
            speeds.append(_speed(asp_id, speed))
            canvases.append(_canvas(acv_id))
            channels.append(_channel(ach_id))
            vocals.append(_vocal_sep(avo_id))
            beats.append(_beats(_uid()))
            audio_mats.append(_audio_material(amat_id, alocal_id, amusic_id,
                                              adst_norm, adst_name, adur))
            audio_segs.append(_audio_segment(
                aseg_id, amat_id, speed,
                min(adur, max(1, int(round(ac * speed)))), tr,
                ac, shot_start + fi,
                [asp_id, acv_id, ach_id, avo_id]))
            kv_map[amat_id] = _kv_entry(amat_id, adst_name)
            mat_entries.append(_mat_entry(alocal_id, adst_norm, adst_name,
                                          adur, 'music', 0, 0, now_us))

    # 可选字幕文本轨(pyJianYingDraft 同款结构): 按时间线绝对位置铺文本,
    # 超出视频末尾/时长无效的条目丢弃, 防异常 SRT 拉爆时间线。
    for tc in (subtitle_clips or []):
        txt = str(tc.get('text') or '').strip()
        st = max(0, int(tc.get('start_us') or 0))
        du = int(tc.get('dur_us') or 0)
        if not txt or du <= 0 or st >= cursor:
            continue
        du = min(du, cursor - st)
        tm_id, ts_id, tsp_id = _uid(), _uid(), _uid()
        speeds.append(_speed(tsp_id))
        text_mats.append(_text_material(tm_id, txt))
        text_segs.append(_text_segment(ts_id, tm_id, st, du, [tsp_id]))

    tracks = [{'attribute': 0, 'flag': 0, 'id': _uid(), 'is_default_name': True,
               'name': '', 'segments': video_segs, 'type': 'video'}]
    if audio_segs:
        tracks.append({'attribute': 0, 'flag': 0, 'id': _uid(),
                       'is_default_name': True, 'name': '',
                       'segments': audio_segs, 'type': 'audio'})
    if text_segs:
        tracks.append({'attribute': 0, 'flag': 0, 'id': _uid(),
                       'is_default_name': True, 'name': '',
                       'segments': text_segs, 'type': 'text'})

    mats = _empty_material_collections()
    mats['audios'] = audio_mats
    mats['beats'] = beats
    mats['canvases'] = canvases
    mats['sound_channel_mappings'] = channels
    mats['speeds'] = speeds
    mats['texts'] = text_mats
    mats['videos'] = video_mats
    mats['vocal_separations'] = vocals

    draft_id = 'draft_%d_%s' % (int(time.time() * 1000),
                                ''.join(random.choice('0123456789abcdefghijklmnopqrstuvwxyz')
                                        for _ in range(8)))
    draft_content = {
        'canvas_config': {'background': None, 'height': height,
                          'ratio': 'original', 'width': width},
        'color_space': 0,
        'config': {
            'adjust_max_index': 1, 'attachment_info': [],
            'combination_max_index': 1, 'export_range': None,
            'extract_audio_last_index': len(audio_segs) + 1,
            'lyrics_recognition_id': '', 'lyrics_sync': True,
            'lyrics_taskinfo': [], 'maintrack_adsorb': True,
            'material_save_mode': 0, 'multi_language_current': 'none',
            'multi_language_list': [], 'multi_language_main': 'none',
            'multi_language_mode': 'none', 'original_sound_last_index': 1,
            'record_audio_last_index': 1, 'sticker_max_index': 1,
            'subtitle_keywords_config': None, 'subtitle_recognition_id': '',
            'subtitle_sync': True, 'subtitle_taskinfo': [],
            'system_font_list': [], 'video_mute': False,
            'zoom_info_params': None,
        },
        'cover': None, 'create_time': now_us, 'duration': cursor,
        'extra_info': None, 'fps': 30, 'free_render_index_mode_on': False,
        'group_container': None, 'id': _uid(),
        'is_drop_frame_timecode': False,
        'keyframe_graph_list': [],
        'keyframes': {'adjusts': [], 'audios': [], 'effects': [],
                      'filters': [], 'handwrites': [], 'stickers': [],
                      'texts': [], 'videos': []},
        'last_modified_platform': _platform_app(),
        'lyrics_effects': [], 'materials': mats, 'mutable_config': None,
        'name': '', 'new_version': NEW_VERSION, 'path': '',
        'platform': _platform_app(), 'relationships': [],
        'render_index_track_mode_on': True, 'retouch_cover': None,
        'source': 'default', 'static_cover_image_path': '',
        'time_marks': None, 'tracks': tracks, 'update_time': now_us,
        'version': DRAFT_VERSION,
    }
    meta_info = {
        'cloud_package_completed_time': '',
        'draft_cloud_capcut_purchase_info': '',
        'draft_cloud_last_action_download': False,
        'draft_cloud_materials': [], 'draft_cloud_purchase_info': '',
        'draft_cloud_template_id': '', 'draft_cloud_tutorial_info': '',
        'draft_cloud_videocut_purchase_info': '', 'draft_cover': '',
        'draft_deeplink_url': '',
        'draft_enterprise_info': {'draft_enterprise_extra': '',
                                  'draft_enterprise_id': '',
                                  'draft_enterprise_name': ''},
        'draft_id': draft_id, 'draft_name': title,
        'draft_fold_path': draft_folder.replace('\\', '/'),
        'draft_root_path': os.path.dirname(draft_folder).replace('\\', '/'),
        'draft_is_ai_packaging_used': False, 'draft_is_ai_shorts': False,
        'draft_is_ai_translate': False, 'draft_is_article_video_draft': False,
        'draft_is_from_deeplink': False, 'draft_is_invisible': False,
        'draft_materials': _draft_meta_groups(mat_entries),
        'draft_materials_copied_info': [], 'draft_new_version': '',
        'draft_removable_storage_device': '', 'draft_segment_extra_info': [],
        'draft_timeline_materials_size_': len(mat_entries), 'draft_type': '',
        'tm_draft_cloud_completed': '', 'tm_draft_cloud_modified': 0,
        'tm_draft_create': now_us, 'tm_draft_modified': now_us,
        'tm_draft_removed': 0, 'tm_duration': cursor,
    }

    def _write(path, obj, indent=None):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=indent)

    _write(os.path.join(draft_folder, 'draft_content.json'), draft_content, 2)
    _write(os.path.join(draft_folder, 'draft_meta_info.json'), meta_info, 2)
    _write(os.path.join(draft_folder, 'key_value.json'), kv_map)
    debug = {
        'export_time': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'project': title, 'draft_path': draft_folder,
        'video_count': len(video_mats), 'audio_count': len(audio_mats),
        'text_count': len(text_mats),
        'duration_us': cursor, 'ratio': str(ratio or '9:16'),
        'order': order,
    }
    _write(os.path.join(draft_folder, 'export_debug.json'), debug, 2)
    with open(os.path.join(draft_folder, 'draft_settings'), 'w',
              encoding='utf-8') as f:
        f.write('[General]\ndraft_create_time=%d\ndraft_last_edit_time=%d\n'
                'real_edit_keys=1\nreal_edit_seconds=0\n'
                % (int(now_us // 1000000), int(now_us // 1000000)))

    try:
        _register_root_meta(draft_root, draft_folder, draft_id, title,
                            cursor, now_us)
    except Exception as e:  # noqa: BLE001 注册失败不影响草稿本体
        _log('root_meta_info 注册失败(可手动在剪映里打开草稿目录): %s' % e)

    _log('draft written: %s' % draft_folder)
    return {'ok': True, 'msg': '已写入剪映草稿: %s' % title,
            'data': {'draft_path': draft_folder, 'draft_name': title,
                     'draft_id': draft_id, 'video_count': len(video_mats),
                     'audio_count': len(audio_mats),
                     'text_count': len(text_mats), 'duration_us': cursor,
                     'duration_seconds': round(cursor / 1000000, 2),
                     'order': order}}


def export_subtitle_draft(video_path: str, srt_path: str, title: str,
                          draft_root: str, ratio: str = '9:16',
                          ffprobe: str = '', log=None) -> dict:
    """源视频 + SRT → 剪映草稿(视频轨整段不掐头 + 字幕文本轨, 防对轴偏移)。"""
    clips = [{'text': e['text'], 'start_us': e['start_us'],
              'dur_us': e['dur_us']} for e in parse_srt(srt_path)]
    if not clips:
        raise DraftExportError('字幕文件为空或解析失败: %s'
                               % os.path.basename(srt_path))
    return export_draft([{'shot_id': 'subtitle', 'shot_no': 1,
                          'video_path': video_path}],
                        title or '字幕草稿', draft_root, ratio=ratio,
                        ffprobe=ffprobe, log=log,
                        head_trim=False, subtitle_clips=clips)
