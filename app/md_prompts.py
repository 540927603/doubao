# -*- coding: utf-8 -*-
"""短剧/漫剧四步工作台 · 提示词编译器与引擎目录(纯函数、零副作用)。

核心铁律:
  1. 所有分镜固定 15 秒(duration=15); 唯一例外 agnes 上游只收 4~12s, 显式按 12s 提交并标注。
  2. AI 与人工只写资产名(小刘 / @小刘), 绝不手写 @图片数字; 程序在编译瞬间按实际
     ref_images 顺序生成 @图片1..N(无空格), 缺失文件先剔除再编号, 绝不悬空引用。
  3. 字幕在生成视频时写入(默认开): H3 六段用纯正向表达, 绝不出现 XCDH_NEG_WORDS 否定词;
     无台词镜头即使字幕开启也写正向「干净原始摄影画面」。
  4. 说话人/主要角色参考图缺失或超引擎上限保不住 → 直接拦截(除非 ignore_missing);
     道具/场景/自定义补充图被裁只记 warnings/cropped。
"""
import json
import os
import re

from . import manga_presets

SHOT_DURATION = 15

# 与 ui/app.js XCDH_NEG_WORDS 完全一致的 Python 正则
XCDH_NEG_RES = [
    (re.compile(r'(不要|不加|无需|禁止|别加|不生成|不出现|无|不)\s*(硬)?字幕'), '否定词字幕'),
    (re.compile(r'(不要|不加|无需|禁止|不出现|无|不)\s*(任何)?(文字|文案|水印字)'), '否定词文字'),
    (re.compile(r'no\s+subtitles?', re.I), 'no subtitles'),
    (re.compile(r'without\s+subtitles?', re.I), 'without subtitles'),
    (re.compile(r'字幕\s*[:：]\s*(无|无字幕|不要)'), '字幕：无'),
    (re.compile(r'(全片)?(无对白|没有对白|不要对白|无旁白配音|不要旁白|无旁白|人声不读描述|不要人声旁白)', re.I), '否定词对白/旁白'),
]
XCDH_POSITIVE = '干净原始摄影画面'
XCDH_HEADS = ['subject_definitions', 'summary', 'retention_analysis',
              'detailed_description', 'overall_soundscape', 'non_diegetic_music']
XCDH_KEEP_MARKERS = ('fully_preserved', 'partially_preserved', 'attribute_transfer',
                     'weak_reference', 'fully_copy', 'partially_copy', 'reference')

ENGINES = [
    {
        'key': 'doubao', 'label': '豆包视频（本机豆包号）', 'group': '豆包通道',
        'queue_type': 'video', 'power_mode': 'free', 'power_key': '',
        'max_images': 9, 'max_audios': 0, 'max_videos': 0, 'supports_audio': False,
        'prompt_limit': 3800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': True, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '使用本机已登录豆包账号生成，耗豆包号额度，0 平台算力；参考图用豆包附件上传(最多 9 张)。',
    },
    {
        'key': 'dbguest', 'label': '视频专区-豆包（账号模式）', 'group': '豆包通道',
        'queue_type': 'ai_db_guest', 'power_mode': 'free', 'power_key': '',
        'max_images': 9, 'max_audios': 0, 'max_videos': 0, 'supports_audio': False,
        'prompt_limit': 3800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': True, 'need_membership': False, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '走视频专区-豆包账号链路（dbg_mode=account），耗豆包号额度，0 平台算力、免卡密闸；参考图最多 9 张。',
    },
    {
        'key': 'h3', 'label': '云端Minimax-H3', 'group': '云端算力',
        'queue_type': 'ai_h3', 'power_mode': 'per_clip', 'power_key': 'ai_h3',
        'max_images': 8, 'max_audios': 3, 'max_videos': 3, 'supports_audio': True,
        'prompt_limit': 3800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'six', 'note': '按次扣算力；参考图实际上限 8 张，支持参考音频，六段式提示词。',
    },
    {
        'key': 'h3s', 'label': '云端 Seedance 2.0 fast', 'group': '云端算力',
        'queue_type': 'ai_h3s', 'power_mode': 'per_clip', 'power_key': 'ai_h3s',
        'max_images': 9, 'max_audios': 0, 'max_videos': 0, 'supports_audio': False,
        'prompt_limit': 3800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '按次扣算力，固定 15 秒；不支持参考音频（用声线文字描述）。',
    },
    {
        'key': 'h3s25', 'label': 'Seedance 2.5', 'group': '云端算力',
        'queue_type': 'ai_h3s25', 'power_mode': 'per_sec', 'power_key': 'ai_h3s25',
        'max_images': 10, 'max_audios': 5, 'max_videos': 5, 'supports_audio': True,
        'prompt_limit': 4800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '按秒扣算力（单价×15秒），支持参考图/参考音频。',
    },
    {
        'key': 'h3s26', 'label': 'Seedance 2.6', 'group': '云端算力',
        'queue_type': 'ai_h3s26', 'power_mode': 'per_sec', 'power_key': 'ai_h3s26',
        'max_images': 10, 'max_audios': 5, 'max_videos': 0, 'supports_audio': True,
        'prompt_limit': 4800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '按秒扣算力（单价×15秒），支持参考图/参考音频。',
    },
    {
        'key': 'happywan', 'label': 'HappyWan', 'group': '云端算力',
        'queue_type': 'ai_happywan', 'power_mode': 'per_sec', 'power_key': 'ai_happywan',
        'max_images': 50, 'max_audios': 10, 'max_videos': 0, 'supports_audio': True,
        'prompt_limit': 4800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '按秒扣算力（单价×15秒），参考图容量大。',
    },
    {
        'key': 'pixverse', 'label': 'PixVerse V7', 'group': '云端算力',
        'queue_type': 'ai_pixverse', 'power_mode': 'per_sec', 'power_key': 'ai_pixverse',
        'max_images': 30, 'max_audios': 5, 'max_videos': 0, 'supports_audio': True,
        'prompt_limit': 4800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': '', 'need_sub': False,
        'format': 'l1l5', 'note': '按秒扣算力（单价×15秒），支持参考图/参考音频。',
    },
    {
        'key': 'rb', 'label': 'Rb国内（RH 国内版工作流）', 'group': 'RB 工作流',
        'queue_type': 'ai_rb', 'power_mode': 'free', 'power_key': '',
        'max_images': 9, 'max_audios': 3, 'max_videos': 3, 'supports_audio': True,
        'prompt_limit': 3800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': 'rh_cn', 'need_sub': False,
        'format': 'l1l5', 'note': '走 RB国内 已登录 RH 账号工作流（rb_free=1 耗 RH 号积分/免费额度，平台算力 0），需卡密会员。标签自动转 <Picture N>。',
    },
    {
        'key': 'rb_intl', 'label': 'Rb国际（RH 国际版工作流）', 'group': 'RB 工作流',
        'queue_type': 'ai_rb', 'power_mode': 'free', 'power_key': '',
        'max_images': 9, 'max_audios': 3, 'max_videos': 3, 'supports_audio': True,
        'prompt_limit': 3800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': True, 'need_rb': 'rh_intl', 'need_sub': False,
        'format': 'l1l5', 'note': '走 RB国际 已登录 RH 账号工作流（rb_free=1 耗 RH 号积分/免费额度，平台算力 0），需卡密会员。标签自动转 <Picture N>。',
    },
    {
        'key': 'xcdh', 'label': 'H3视频专区（套餐内）', 'group': '套餐专区',
        'queue_type': 'ai_xcdh', 'power_mode': 'sub', 'power_key': '',
        'max_images': 9, 'max_audios': 1, 'max_videos': 0, 'supports_audio': True,
        'prompt_limit': 4800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 15,
        'need_doubao': False, 'need_membership': False, 'need_rb': '', 'need_sub': True,
        'format': 'six', 'note': '需已开通 H3视频专区/多专区套餐；按套餐档位出 15 秒，套餐内不逐镜扣平台算力、免卡密闸。',
    },
    {
        'key': 'agnes', 'label': '排队多专区（agnes · 实际 12s）', 'group': '套餐专区',
        'queue_type': 'ai_agnes', 'power_mode': 'sub', 'power_key': '',
        'max_images': 5, 'max_audios': 3, 'max_videos': 1, 'supports_audio': True,
        'prompt_limit': 4800, 'ratios': ['16:9', '9:16'], 'fixed_sec': 15, 'eff_seconds': 12,
        'need_doubao': False, 'need_membership': False, 'need_rb': '', 'need_sub': True,
        'format': 'l1l5',
        'note': '重要：agnes 上游仅支持 4~12 秒，选中后本镜按 12 秒提交（分镜脚本仍为 15 秒设计，节奏等比压缩到 12 秒）；与 H3视频专区共用套餐，套餐内不逐镜扣算力。',
    },
]
ENGINE_MAP = {e['key']: e for e in ENGINES}

RB_BUILTIN_PRESETS = [
    {'key': 'h3_fast', 'label': '极速标准图 h3_fast（4-15s，默认推荐）'},
    {'key': 'h3_bf16', 'label': '满血图 h3_bf16（1-15s 高质）'},
    {'key': 'h3_civil', 'label': '文戏 h3_civil（4-15s）'},
    {'key': 'h3_combat', 'label': '武戏 h3_combat（4-15s 动作）'},
]

AUDIO_EXTS = ('.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac')
_IMG_TAG_RE = re.compile(r'@图片\s*\d+|<Picture\s+\d+>', re.I)
_AUD_TAG_RE = re.compile(r'@音频\s*\d+|<Audio\s+\d+>', re.I)


def _s(v, n=0):
    t = str(v or '').strip()
    return t[:n] if n > 0 else t


def clean_style_prompt(project: dict, six: bool = False, subtitle_on: bool = True) -> str:
    sk = str(project.get('style_key') or 'real')
    sp = str(project.get('style_prompt') or '').strip()
    if not sp:
        sp = (manga_presets.PRESET_MAP.get(sk) or {}).get('prompt') or manga_presets.PRESETS[0]['prompt']
    if six:
        sp = re.sub(r'画面干净无文字', XCDH_POSITIVE, sp)
        for rx, _ in XCDH_NEG_RES:
            sp = rx.sub(XCDH_POSITIVE, sp)
        while (XCDH_POSITIVE + XCDH_POSITIVE) in sp or (XCDH_POSITIVE + '，' + XCDH_POSITIVE) in sp or (XCDH_POSITIVE + ', ' + XCDH_POSITIVE) in sp:
            sp = sp.replace(XCDH_POSITIVE + XCDH_POSITIVE, XCDH_POSITIVE)
            sp = sp.replace(XCDH_POSITIVE + '，' + XCDH_POSITIVE, XCDH_POSITIVE)
            sp = sp.replace(XCDH_POSITIVE + ', ' + XCDH_POSITIVE, XCDH_POSITIVE)
        sp = sp.replace('干净' + XCDH_POSITIVE, XCDH_POSITIVE)
    elif subtitle_on:
        sp = re.sub(r'[，,]?\s*画面干净无文字', '', sp)
        sp = re.sub(r'[，,]?\s*无文字', '', sp)
    return sp.strip(' ,，;；')


def _clean_dialogue_text(text: str, six: bool) -> str:
    t = _s(text)
    t = t.replace('……', '').replace('…', '').replace('...', '')
    t = re.sub(r'\s+', ' ', t).strip()
    if six:
        t = t.replace('<d>', '').replace('</d>', '')
        if t and t[-1] not in '。！？!?':
            t += '。'
    return t


def _clean_override(ov: str, six: bool = False) -> str:
    s = str(ov or '')
    s = _IMG_TAG_RE.sub('', s)
    s = _AUD_TAG_RE.sub('', s)
    s = s.replace('<d>', '').replace('</d>', '')
    for h in XCDH_HEADS:
        s = re.sub(r'^\s*' + h + r'\s*[:：]\s*', '', s, flags=re.M)
    s = re.sub(r'[ \t]{2,}', ' ', s).strip()
    if six:
        for rx, _ in XCDH_NEG_RES:
            s = rx.sub(XCDH_POSITIVE, s)
    return s.strip()


def match_asset(name: str, assets: list, kind: str = ''):
    """按名字/@名字/别名/「名·变体」「名(变体)」匹配资产 → (asset|None, variant_name|None)。"""
    raw = _s(name)
    if not raw:
        return None, None
    raw_clean = raw.lstrip('@').strip().strip('「」《》""\'\'')
    vname = None
    base = raw_clean
    m = re.match(r'^([^·(（]+)[·(（]([^)）]+)[)）]?$', raw_clean)
    if m:
        base = m.group(1).strip()
        vname = m.group(2).strip() or None

    def _norm(x):
        return _s(x).lstrip('@').strip().lower()

    pool = [a for a in (assets or []) if not kind or a.get('kind') == kind]
    nb = _norm(base)
    nraw = _norm(raw_clean)
    for a in pool:
        names = [_norm(a.get('name'))] + [_norm(x) for x in (a.get('aliases') or [])]
        if nraw in names or nb in names:
            return a, vname
    for a in pool:
        names = [_norm(a.get('name'))] + [_norm(x) for x in (a.get('aliases') or [])]
        for nm in names:
            if not nm:
                continue
            if (len(nb) >= 2 and nb in nm) or (len(nm) >= 2 and nm in nb):
                return a, vname
    return None, vname


def _find_variant(asset: dict, variant_name: str = '', outfit_desc: str = ''):
    vs = asset.get('variants') or []
    if not vs:
        return None
    if variant_name:
        for v in vs:
            if v.get('name') == variant_name:
                return v
        for v in vs:
            if variant_name in (v.get('name') or '') or (v.get('name') or '') in variant_name:
                return v
    if outfit_desc:
        od = outfit_desc.strip()
        for v in vs:
            if v.get('name') and v['name'] in od:
                return v
        for v in vs:
            if (v.get('outfit_desc') or '').strip() and od in (v.get('outfit_desc') or ''):
                return v
    return None


def _outfit_for(shot: dict, asset: dict) -> str:
    od = shot.get('outfit') if isinstance(shot.get('outfit'), dict) else {}
    names = [asset.get('name')] + list(asset.get('aliases') or [])
    for k in list(od.keys()):
        for nm in names:
            if k == nm or (k and nm and (nm in k or k in nm)):
                return _s(od.get(k), 200)
    return ''


def _speaker_order(shot: dict) -> list:
    order = []
    for d in (shot.get('dialogues') or []):
        r = _s(d.get('role')) if isinstance(d, dict) else ''
        if r and r != '旁白' and r not in order:
            order.append(r)
    for r in (shot.get('speakers') or []):
        r = _s(r)
        if r and r != '旁白' and r not in order:
            order.append(r)
    return order


def select_refs(shot: dict, assets: list, engine_key: str,
                engine_opts: dict = None, for_preview: bool = False) -> dict:
    eng = ENGINE_MAP.get(engine_key) or ENGINE_MAP['doubao']
    opts = engine_opts or {}
    try:
        max_images = int(opts.get('max_images') or eng['max_images'])
    except Exception:  # noqa: BLE001
        max_images = eng['max_images']
    max_images = max(0, max_images)
    ignore_missing = bool(int(shot.get('ignore_missing') or 0))

    # 2026-12-25(第五十七批): 名字对不上资产库, 原��是**静默跳过** ——
    #   这个角色就没进参考图, 只剩文字描述, 角色会变脸, 而界面一个字都不提示。
    #   现在显式记下来: 说话角色直接拦这一镜(必须先补资产), 其它只警告但摆到界面上。
    unmatched, unmatched_main = [], []

    def _unmatched(kind, name, why, main=False):
        nm = _s(name, 40)
        if not nm:
            return
        for u in unmatched:
            if u['kind'] == kind and u['name'] == nm:
                return
        unmatched.append({'kind': kind, 'name': nm, 'why': why})
        if main:
            unmatched_main.append(unmatched[-1])

    speaker_names = _speaker_order(shot)
    speaker_assets, speaker_seen = [], set()
    for sn in speaker_names:
        a, _ = match_asset(sn, assets, 'role')
        if not a:
            a, _ = match_asset(sn, assets)
        if a and int(a['id']) not in speaker_seen:
            speaker_seen.add(int(a['id']))
            speaker_assets.append(a)
        elif not a:
            _unmatched('role', sn, '说话角色在资产库里没找到(名字对不上)', main=True)

    cast_names = [_s(x) for x in (shot.get('cast') or []) if _s(x)]
    cast_assets, cast_seen = [], set(speaker_seen)
    for cn in cast_names:
        a, vn = match_asset(cn, assets, 'role')
        if not a:
            a, vn2 = match_asset(cn, assets)
            vn = vn or vn2
        if a and int(a['id']) not in cast_seen:
            cast_seen.add(int(a['id']))
            cast_assets.append((a, vn))
        elif not a:
            _unmatched('role', cn, '出场角色在资产库里没找到(名字对不上)')

    candidates = []  # (tier, is_main, ref_dict)  tier: 0 speaker,1 cast,2 scene,3 prop,4 custom

    def _role_ref(a, is_speaker, variant_hint=''):
        outfit_txt = _outfit_for(shot, a)
        v = _find_variant(a, variant_hint, outfit_txt)
        main_img = _s(a.get('image_path'))
        main_ok = bool(main_img and os.path.isfile(main_img))
        var_img = _s(v.get('image_path')) if v else ''
        var_ok = bool(var_img and os.path.isfile(var_img))
        path, vid, vname = main_img, 0, ''
        note = ''
        if v and var_ok:
            path, vid, vname = var_img, int(v['id']), _s(v.get('name'))
        elif v and main_ok:
            note = '造型「%s」参考图未生成，暂用主定妆照并以文字描述本镜服装' % _s(v.get('name'))
        elif not main_ok and v and not var_ok and v.get('image_path'):
            path, vid, vname = var_img, int(v['id']), _s(v.get('name'))
        need_image = int(a.get('need_image', 1) or 0)
        is_main = bool(is_speaker or need_image)
        return {
            'kind': 'role', 'asset_id': int(a['id']), 'variant_id': vid,
            'name': a.get('name'), 'variant_name': vname,
            'outfit_desc': (v.get('outfit_desc') if v else '') or outfit_txt,
            'appearance': a.get('appearance') or '',
            'path': path, 'main_path': main_img,
            'exists': bool(path and os.path.isfile(path)),
            'is_speaker': bool(is_speaker), 'is_main': is_main, 'need_image': need_image,
            'note': note,
        }

    for a in speaker_assets:
        _, vh = match_asset(a['name'], assets, 'role')
        for sn in speaker_names:
            m2, v2 = match_asset(sn, assets, 'role')
            if m2 and int(m2['id']) == int(a['id']) and v2:
                vh = v2
                break
        candidates.append((0, True, _role_ref(a, True, vh or '')))

    for a, vh in cast_assets:
        candidates.append((1, int(a.get('need_image', 1) or 0) == 1,
                           _role_ref(a, False, vh or '')))

    sc_name = _s(shot.get('scene_name'))
    if sc_name:
        sa, svh = match_asset(sc_name, assets, 'scene')
        if sa:
            svar = _find_variant(sa, svh or '', sc_name)
            spath = _s(sa.get('image_path'))
            if svar and _s(svar.get('image_path')) and os.path.isfile(_s(svar.get('image_path'))):
                spath = _s(svar.get('image_path'))
            candidates.append((2, False, {
                'kind': 'scene', 'asset_id': int(sa['id']),
                'variant_id': int(svar['id']) if svar else 0,
                'name': sa.get('name'),
                'variant_name': _s(svar.get('name')) if svar else '',
                'outfit_desc': '', 'appearance': sa.get('appearance') or '',
                'path': spath,
                'exists': bool(spath and os.path.isfile(spath)),
                'is_speaker': False, 'is_main': False, 'need_image': int(sa.get('need_image', 0) or 0),
                'note': '',
            }))
        else:
            _unmatched('scene', sc_name, '场景在资产库里没找到(名字对不上)')

    for pn in (shot.get('props') or []):
        pa, _ = match_asset(pn, assets, 'prop')
        if not pa:
            _unmatched('prop', pn, '道具在资产库里没找到(名字对不上)')
            continue
        pp = _s(pa.get('image_path'))
        candidates.append((3, False, {
            'kind': 'prop', 'asset_id': int(pa['id']), 'variant_id': 0,
            'name': pa.get('name'), 'variant_name': '', 'outfit_desc': '',
            'appearance': pa.get('appearance') or '', 'path': pp,
            'exists': bool(pp and os.path.isfile(pp)),
            'is_speaker': False, 'is_main': False, 'need_image': int(pa.get('need_image', 0) or 0),
            'note': '',
        }))

    for cp in (shot.get('custom_ref_images') or []):
        cp = _s(cp)
        if not cp:
            continue
        candidates.append((4, False, {
            'kind': 'custom', 'asset_id': 0, 'variant_id': 0,
            'name': os.path.basename(cp), 'variant_name': '', 'outfit_desc': '',
            'appearance': '', 'path': cp,
            'exists': bool(os.path.isfile(cp)),
            'is_speaker': False, 'is_main': False, 'need_image': 0, 'note': '',
        }))

    warnings, cropped, missing_main, missing_other = [], [], [], []
    kept, pool = [], []
    for tier, _, ref in candidates:
        if ref['kind'] == 'custom':
            key = ('c', ref['path'])
        else:
            key = (ref['kind'], ref['asset_id'])
        if any(k == key for k, _ in pool):
            continue
        pool.append((key, (tier, ref)))

    # 先分离文件缺失项
    present_pool = []
    for key, (tier, ref) in pool:
        ok_file = bool(ref['exists'])
        if not ok_file:
            label = ref['name'] + ('（%s）' % ref['variant_name'] if ref.get('variant_name') else '')
            if ref['kind'] == 'role' and ref['is_main'] and not ignore_missing:
                missing_main.append(label)
            else:
                missing_other.append(label)
            if not for_preview:
                continue
        # 2026-12-25(第五十七批): 预览也记缺失(只是不丢引用) —— 原预览说"这镜没问题",
        #   正式派发才拦, 客户在预检弹窗里看到的和实际发出去的对不上。
        present_pool.append((tier, ref))

    # 超上限裁剪: custom(4) → prop(3) → scene(2) → 非主非说话角色(1且非is_main) 先裁;
    # 说话人(0) 与 need_image=1 的 cast 角色(1) 绝不主动裁, 保不住就拦截。
    def _drop_rank(item):
        tier, ref = item
        if tier == 4:
            return 0
        if tier == 3:
            return 1
        if tier == 2:
            return 2
        if tier == 1 and not ref['is_main']:
            return 3
        return 9  # 保护对象

    droppable = sorted([x for x in present_pool if _drop_rank(x) < 9],
                       key=lambda x: -_drop_rank(x))
    protected = [x for x in present_pool if _drop_rank(x) >= 9]
    to_drop = set()
    overflow = max(0, len(present_pool) - max_images)
    for x in droppable:
        if overflow <= 0:
            break
        to_drop.add(id(x[1]))
        cropped.append(x[1]['name'] + (('（%s）' % x[1]['variant_name']) if x[1].get('variant_name') else ''))
        overflow -= 1
    protected_count = len(protected)
    main_overflow = protected_count > max_images

    selected = [ref for _, ref in present_pool if id(ref) not in to_drop]
    # 保持优先级顺序: speaker → cast → scene → prop → custom (present_pool 本身即按 candidates 顺序)
    for ref in selected:
        if ref.get('note'):
            warnings.append(ref['note'])
        if for_preview and not ref['exists']:
            warnings.append('参考图待生成/文件不存在：%s（预览按规划编号展示，正式提交前需先生成）' % ref['name'])

    for r in cropped:
        warnings.append('超出 %s 参考图上限(%d张)，已裁剪非核心参考：%s' % (eng['label'], max_images, r))
    if missing_other:
        warnings.append('以下次要参考图缺失/未生成，已自动跳过：%s' % '、'.join(missing_other))

    ok = True
    msg = ''
    if unmatched_main and not ignore_missing:
        ok = False
        msg = ('本镜说话角色 %s 在资产库里没找到(名字对不上)。'
               '请到「① 资产归纳」补上这个角色, 或把本镜改成资产库里已有的名字; '
               '也可以勾选该镜「忽略缺失参考图」先出片(会有变脸风险)。'
               % '、'.join(u['name'] for u in unmatched_main))
    elif main_overflow and not ignore_missing:
        ok = False
        sp_n = sum(1 for r in selected if r.get('is_speaker'))
        msg = ('本镜说话角色与需图主演共 %d 位，超过 %s 参考图上限 %d 张（非主演次要参考已裁光仍放不下主演）。'
               '请精简本镜同场主演、勾选「忽略缺失参考图」或换用参考图上限更高的引擎。'
               % (len(protected), eng['label'], max_images))
    elif missing_main and not ignore_missing:
        ok = False
        msg = ('本镜主要出场角色缺少参考图：%s。请先在第 1 步生成这些角色的定妆/造型参考图，'
               '或在第 2 步勾选该镜「忽略缺失参考图」。' % '、'.join(missing_main))
    elif ignore_missing and (missing_main or main_overflow or unmatched_main):
        warnings.append('已勾选「忽略缺失参考图」，缺失主演/未匹配角色将仅凭文字外观描述生成（有变脸风险）')
    unmatched_other = [u for u in unmatched if u not in unmatched_main]
    if unmatched_other:
        warnings.append('本镜有资产在资产库里没找到(名字对不上, 这部分按文字描述生成): %s'
                        % '、'.join(u['name'] for u in unmatched_other))

    labels = []
    for i, ref in enumerate(selected, 1):
        tag = '@图片%d' % i
        desc = ref['name']
        if ref['kind'] == 'custom':
            desc = '补充参考图(%s)' % ref['name']
        elif ref.get('variant_name'):
            desc = '%s（造型：%s）' % (ref['name'], ref['variant_name'])
        ref['tag'] = tag
        ref['label'] = '%s = %s' % (tag, desc)
        labels.append(ref['label'])

    return {
        'ok': ok, 'msg': msg, 'refs': selected,
        'ref_images': [r['path'] for r in selected],
        'missing': missing_main + missing_other,
        'missing_main': missing_main, 'missing_other': missing_other,
        'unmatched': unmatched, 'unmatched_main': unmatched_main,
        'unmatched_other': unmatched_other,
        'warnings': warnings, 'cropped': cropped,
        'max_images': max_images, 'labels': labels,
    }


def select_audios(shot: dict, engine_key: str, engine_opts: dict = None,
                  voice_samples: dict = None):
    eng = ENGINE_MAP.get(engine_key) or ENGINE_MAP['doubao']
    opts = engine_opts or {}
    supports = eng['supports_audio'] and eng['max_audios'] > 0
    if 'supports_audio' in opts:
        supports = bool(opts.get('supports_audio')) and eng['max_audios'] > 0
    max_aud = int(eng['max_audios'] or 0)
    if opts.get('max_audios') is not None:
        try:
            max_aud = min(max_aud, int(opts.get('max_audios') or 0))
        except Exception:  # noqa: BLE001
            pass
    if not supports or max_aud <= 0:
        return [], {}
    vs = voice_samples if isinstance(voice_samples, dict) else {}
    paths, amap = [], {}
    for role in _speaker_order(shot):
        if role in amap or len(paths) >= max_aud:
            continue
        cand = ''
        for key in (role, role.lstrip('@').strip()):
            if vs.get(key):
                cand = _s(vs.get(key))
                break
        if not cand:
            continue
        ext = os.path.splitext(cand)[1].lower()
        if ext not in AUDIO_EXTS or not os.path.isfile(cand):
            continue
        paths.append(cand)
        amap[role] = len(paths)
    return paths, amap


def to_rb_tags(prompt: str) -> str:
    t = _IMG_TAG_RE.sub(lambda m: '<Picture %s>' % re.findall(r'\d+', m.group(0))[0], prompt)
    t = _AUD_TAG_RE.sub(lambda m: '<Audio %s>' % re.findall(r'\d+', m.group(0))[0], t)
    return t


def max_img_tag(prompt: str) -> int:
    """提示词里出现过的最大图片编号(0 = 没引用)。rb 引擎的提示词会转成 <Picture N>。"""
    t = str(prompt or '')
    nums = [int(x) for x in re.findall(r'@图片(\d+)', t)]
    nums += [int(x) for x in re.findall(r'<Picture\s*(\d+)\s*>', t, re.I)]
    return max(nums) if nums else 0


def lint_six_prompt(prompt: str, n_img: int, n_aud: int = 0) -> list:
    """返回问题列表(空列表=通过)。兼容 xcdhLint 的 bad 与关键 warn 规则。"""
    t = str(prompt or '')
    problems = []
    pos = -1
    for h in XCDH_HEADS:
        m = re.search(r'^\s*' + re.escape(h) + r'\s*[:：]', t, re.M)
        if not m:
            problems.append('缺少字段 %s' % h)
            return problems
        if m.start() < pos:
            problems.append('字段顺序错误 %s' % h)
        pos = m.start()

    for kind, cap in (('图片', n_img), ('音频', n_aud)):
        nums = [int(x) for x in re.findall(r'@%s(\d+)' % kind, t)]
        mx = max(nums) if nums else 0
        if mx > cap:
            problems.append('引用了未传的 @%s%d（实际只有 %d 个）' % (kind, mx, cap))
        if cap > 0 and mx == 0:
            problems.append('传了 %d 个%s素材但提示词未点名绑定' % (cap, kind))

    m = re.search(r'^retention_analysis\s*[:：]([\s\S]*?)(?=^[A-Za-z_][A-Za-z0-9_]*\s*[:：]|\Z)', t, re.M)
    if m:
        body = m.group(1)
        if re.search(r'\(S\d', body) or re.search(r'<d>', body, re.I):
            problems.append('retention_analysis 含台词或(Sx)编号')
        for ln in body.split('\n'):
            ln = ln.strip()
            if not ln or ':' not in ln and '：' not in ln:
                continue
            if not any(k in ln for k in XCDH_KEEP_MARKERS):
                problems.append('retention 行缺少合法关系词: %s' % ln[:30])
                break

    for rx, why in XCDH_NEG_RES:
        hit = rx.search(t)
        if hit:
            problems.append('命中禁用否定词「%s」(%s)' % (hit.group(0), why))
    if re.search(r'</d>[.。!！?？,，]', t):
        problems.append('</d> 后紧跟标点')
    if re.search(r'<d>[^<]*(\.\.\.|……)', t):
        problems.append('台词含省略号')
    if t.count('<d>') != t.count('</d>'):
        problems.append('<d> 标签不配对')
    mdd = re.search(r'^detailed_description\s*[:：]([\s\S]*?)(?=^[A-Za-z_][A-Za-z0-9_]*\s*[:：]|\Z)', t, re.M)
    dd = mdd.group(1) if mdd else ''
    if len(re.sub(r'\s', '', dd)) < 120:
        problems.append('detailed_description 正文不足 120 字')
    return problems


def _six_prompt(shot: dict, project: dict, sel: dict, ref_audios: list, audio_map: dict,
                subtitle_on: bool, limit: int, compact: int) -> str:
    refs = sel['refs']
    ratio = project.get('ratio') if project.get('ratio') in ('9:16', '16:9') else '9:16'
    style = clean_style_prompt(project, six=True, subtitle_on=subtitle_on)
    app_cut = 120 if compact >= 1 else 240
    ov = _clean_override(shot.get('prompt_override'), six=True)

    # 1. subject_definitions: 为每个参考图 Subject 建绑定, 额外为未带图的主演补纯文字外貌 Subject
    subj_lines = []
    subj_meta = []  # (subj_idx, name, kind, ref_or_None)
    for i, r in enumerate(refs, 1):
        tag = '@图片%d' % i
        kind_cn = {'role': '角色', 'scene': '场景', 'prop': '道具', 'custom': '补充画面'}[r['kind']]
        if r['kind'] == 'role':
            if r.get('variant_name') or r.get('outfit_desc'):
                desc = ('%s 是 %s 中的%s「%s」，五官、脸型、发型与体型完全以 %s 为准；'
                        '本镜服装造型严格为：%s，保持长相不变、只按此造型呈现。'
                        % (('<Subject %d>' % i), tag, kind_cn, r['name'], tag,
                           r.get('outfit_desc') or r['variant_name']))
            else:
                desc = ('<Subject %d> 是 %s 中的角色「%s」，五官、脸型、发型、体型与整体气质完全以 %s 为准（%s）。'
                        % (i, tag, r['name'], tag, _s(r.get('appearance'), app_cut)))
        elif r['kind'] == 'scene':
            desc = ('<Subject %d> 是 %s 中的场景「%s」，空间布局、建筑风格、色调与光影氛围以 %s 为准（%s）。'
                    % (i, tag, r['name'], tag, _s(r.get('appearance'), app_cut)))
        elif r['kind'] == 'prop':
            desc = ('<Subject %d> 是 %s 中的道具「%s」，外观形状、材质、颜色与细节以 %s 为准。'
                    % (i, tag, r['name'], tag))
        else:
            desc = '<Subject %d> 来自 %s 的补充视觉参考，用于锁定画面质感与构图细节。' % (i, tag)
        subj_lines.append(desc)
        subj_meta.append((i, r['name'], r['kind'], r))

    # 纯文字补充的出场角色(未进参考图槽位): 用 <Subject K> 不给图片标签, 防止模型找不存在的图
    next_subj = len(refs) + 1
    extra_roles = []
    known_names = {r['name'] for r in refs if r['kind'] == 'role'}
    for nm in (_speaker_order(shot) + [_s(x) for x in (shot.get('cast') or [])]):
        if not nm or nm in known_names or any(e['name'] == nm for e in extra_roles):
            continue
        a = None
        for ast in (shot.get('_assets_cache') or []):
            if ast.get('name') == nm:
                a = ast
                break
        extra_roles.append({'name': nm, 'appearance': (a or {}).get('appearance') or ''})

    if ref_audios:
        for j, ap in enumerate(ref_audios, 1):
            owner = next((k for k, v in audio_map.items() if v == j), '')
            subj_lines.append('@音频%d 是角色「%s」的参考声线音频，音色、音高与说话质感以该音频为基准。' % (j, owner or '说话角色'))
    if extra_roles and compact < 3:
        for er in extra_roles[:4]:
            subj_lines.append('<Subject %d> 是未附参考图的角色「%s」，外形设定：%s。'
                              % (next_subj, er['name'], _s(er['appearance'], 80) or '符合剧情身份的鲜明外形'))
            subj_meta.append((next_subj, er['name'], 'role_text', None))
            next_subj += 1

    # 2. summary
    sum_tag = '[reference generation + audio reference]' if ref_audios else '[reference generation]'
    role_names = [r['name'] for r in refs if r['kind'] == 'role']
    sc_ref = next((r['name'] for r in refs if r['kind'] == 'scene'), _s(shot.get('scene_name'), 30))
    summary_txt = ('%s 本段15秒短剧镜头由%s在场景「%s」中共同演绎，剧情要点：%s。'
                   '全片统一画风：%s。画面比例 %s。'
                   % (sum_tag, '、'.join(role_names) if role_names else '画面主体',
                      sc_ref or '剧情场景', _s(shot.get('summary') or shot.get('title'), 90 if compact else 160),
                      style[:120 if compact else 220], ratio))

    # 3. retention_analysis
    ret_lines = []
    for idx, name, kind, ref in subj_meta:
        if kind == 'scene':
            det = '空间结构、建筑色调与场景光影保持参考图一致'
        elif kind == 'prop':
            det = '道具外形、材质与颜色保持一致，不形变不漂移'
        elif kind == 'role_text':
            det = '按文字外形设定呈现该角色，全片造型前后一致'
        else:
            det = '五官脸型、发型体型与参考图完全一致，服装严格按本镜指定造型呈现，只换衣服不换脸'
        ret_lines.append('<Subject %d> (appears in [Shot 1]): fully_preserved - %s' % (idx, det))
    for j in range(1, len(ref_audios) + 1):
        ret_lines.append('@音频%d (used in [Shot 1]): reference - 作为对应说话角色的声线音色基准' % j)

    # 4. detailed_description
    beats_cut = 170 if compact >= 2 else (240 if compact >= 1 else 360)
    b1 = _s(shot.get('beat1'), beats_cut) or _s(shot.get('visual_desc'), 300)
    b2 = _s(shot.get('beat2'), beats_cut) or _s(shot.get('summary'), 180)
    b3 = _s(shot.get('beat3'), beats_cut) or _s(shot.get('end_state'), 180)
    cam = '，'.join(x for x in [_s(shot.get('shot_size'), 20), _s(shot.get('camera_move'), 30),
                                _s(shot.get('lighting'), 40)] if x)
    eff_sec = 15

    dd_parts = ['[Shot 1] 单镜头连续叙事，全程 %d 秒。' % eff_sec]
    if cam:
        dd_parts.append('镜头语言：%s。' % cam)
    if shot.get('prev_link') and compact < 2:
        dd_parts.append('开场承接上一镜状态：%s。' % _s(shot.get('prev_link'), 80 if compact else 140))
    if _s(shot.get('visual_desc'), 0):
        dd_parts.append('核心画面：%s。' % _s(shot.get('visual_desc'), 220 if compact >= 2 else 360))
    dd_parts.append('0-4秒：%s。' % b1.rstrip('。'))
    dd_parts.append('4-11秒：%s。' % b2.rstrip('。'))
    dd_parts.append('11-15秒：%s。' % b3.rstrip('。'))
    if shot.get('end_state') and compact < 2:
        dd_parts.append('结尾定格状态：%s。' % _s(shot.get('end_state'), 120))
    for idx, name, kind, ref in subj_meta:
        if kind == 'role' and ref is not None:
            od = ref.get('outfit_desc') or ''
            tag = '@图片%d' % idx
            dd_parts.append('%s 的五官长相严格以 %s 与 <Subject %d> 为准，服装造型为「%s」，面部特征全程稳定。'
                            % (name, tag, idx, od or '与参考图一致的服装'))
        elif kind == 'scene' and ref is not None:
            dd_parts.append('场景环境严格对应 @图片%d 的空间与光影。' % idx)

    dlg_lines = []
    s_idx = 0
    s_map = {}
    dialogues = shot.get('dialogues') or []
    for d in dialogues:
        role = _s(d.get('role'), 30)
        txt = _clean_dialogue_text(d.get('text'), True)
        if not role or not txt:
            continue
        emo = _s(d.get('emotion'), 30) or '情绪贴合剧情、自然生动'
        vdesc = _s((shot.get('voice') or {}).get(role), 60)
        tone = vdesc or '音色贴合角色人设、吐字清晰'
        if role == '旁白':
            dlg_lines.append('画外旁白响起（画面中所有人物嘴唇保持闭合、无人开口），以%s的旁白声线、%s的语气娓娓道来 <d>[Chinese] %s</d>' % (tone, emo, txt))
        else:
            if role not in s_map:
                s_idx += 1
                s_map[role] = s_idx
            sn = s_map[role]
            aud_note = ''
            if role in audio_map:
                aud_note = '（声线参考 @音频%d）' % audio_map[role]
            # </d> 后直接换行, 不加任何标点
            dlg_lines.append('(S%d) %s%s以%s的声线、%s的语气开口说 <d>[Chinese] %s</d>' % (sn, role, aud_note, tone, emo, txt))
    if dlg_lines:
        dd_parts.append('角色按以下顺序开口说话，每句台词说完嘴唇自然闭合，未轮到说话的角色嘴唇保持闭合、不发出人声：\n' + '\n'.join(dlg_lines))

    has_spoken_dlg = any(_clean_dialogue_text(d.get('text'), True) for d in dialogues if _s(d.get('role')) != '旁白')
    if subtitle_on and dialogues and has_spoken_dlg:
        dd_parts.append('字幕呈现要求：当角色开口说话时，画面底部安全区同步显示与当前这句台词原文完全一致的清晰中文字幕，字形端正准确、一字不差、不多字不漏字，说话开始同步出现、说完即消失；白字配细黑边，位置固定在画面底部安全区、避开人物面部区域。')
    else:
        dd_parts.append('画面风格要求：%s，纯画面无叠加，构图干净通透。' % XCDH_POSITIVE)

    dd_parts.append('全片画风统一为：%s。画面比例 %s，所有出场人物造型与场景保持前后一致，多人同框站位清晰、动作连贯自然，单幅完整电影画面构图。' % (style, ratio))
    if ov and compact < 3:
        dd_parts.append('补充导演要求：%s' % _s(ov, 240 if compact >= 1 else 600))

    # 5/6. 音景与配乐
    has_bgm = not (shot.get('voice') and any('安静' in str(v) for v in (shot.get('voice') or {}).values()))
    soundscape = ('overall_soundscape: 现场环境声与动作音效真实细腻（脚步、衣物摩擦、门窗或道具互动声贴合动作），'
                  '空间感与场景「%s」一致；有人说话时人声清晰靠前，其余时段只保留自然环境声与动作音效。' % (sc_ref or '当前场景'))
    music = 'non_diegetic_music: 配乐情绪贴合本镜剧情氛围（%s），旋律克制不抢戏，说话时段自动压低音量衬托人声。' % (_s(shot.get('title'), 20) or '剧情推进')
    if not has_bgm:
        music = 'non_diegetic_music: 轻柔氛围底乐铺底，音量极低，仅在关键情绪点轻微起伏。'

    prompt = '\n'.join([
        'subject_definitions:\n' + '\n'.join(subj_lines),
        'summary: ' + summary_txt,
        'retention_analysis:\n' + '\n'.join(ret_lines),
        'detailed_description:\n' + '\n'.join(dd_parts),
        soundscape,
        music,
    ])
    return prompt


def _l1l5_prompt(shot: dict, project: dict, sel: dict, ref_audios: list, audio_map: dict,
                 subtitle_on: bool, limit: int, compact: int, engine_key: str) -> str:
    refs = sel['refs']
    ratio = project.get('ratio') if project.get('ratio') in ('9:16', '16:9') else '9:16'
    style = clean_style_prompt(project, six=False, subtitle_on=subtitle_on)
    app_cut = 100 if compact >= 1 else 220
    beats_cut = 150 if compact >= 2 else (220 if compact >= 1 else 360)
    eff_sec = (ENGINE_MAP.get(engine_key) or {}).get('eff_seconds', 15) or 15
    ov = _clean_override(shot.get('prompt_override'))

    # L1 人物关联
    l1 = []
    role_refs = [r for r in refs if r['kind'] == 'role']
    for i, r in enumerate(refs, 1):
        tag = '@图片%d' % i
        if r['kind'] == 'role':
            if r.get('variant_name') or r.get('outfit_desc'):
                l1.append('%s 是%s（五官、脸型、发型、体型完全锁定%s，严格保持同一张脸；本镜服装造型以该图及文字为准：%s，只换衣服不换脸）。'
                          % (tag, r['name'], tag, _s(r.get('outfit_desc') or r['variant_name'], 100)))
            else:
                l1.append('%s 是%s（五官、脸型、发型、体型、年龄感完全以 %s 为准，%s）。'
                          % (tag, r['name'], tag, _s(r.get('appearance'), app_cut)))
        elif r['kind'] == 'scene':
            l1.append('%s 是本镜主场景「%s」的环境参考（空间布局、建筑风格、色调光影以 %s 为准）。' % (tag, r['name'], tag))
        elif r['kind'] == 'prop':
            l1.append('%s 是道具「%s」的外观参考（形状、材质、颜色严格以 %s 为准）。' % (tag, r['name'], tag))
        else:
            l1.append('%s 是补充参考图（用于参考画面质感、构图或指定细节）。' % tag)

    # 纯文字补位角色(未绑图的说话人/出演者)
    known_role_names = {r['name'] for r in role_refs}
    extra_txt = []
    for nm in _speaker_order(shot):
        if nm not in known_role_names:
            extra_txt.append(nm)

    # L2 场景与道具关联
    sc_name = _s(shot.get('scene_name'))
    sc_ref = next((r for r in refs if r['kind'] == 'scene'), None)
    l2 = []
    if sc_name:
        l2.append('本镜场景为「%s」%s，场景结构、时代背景与光影色调全镜统一。'
                  % (sc_name, ('，严格以对应场景参考图为准' if sc_ref else '')))
    else:
        l2.append('场景与道具：' + (_s(shot.get('visual_desc'), 120 if compact else 240) or '贴合剧情的真实环境'))
    if shot.get('props'):
        l2.append('本镜关键道具：%s（外观材质与对应道具参考图一致，不随意变形或增减）。' % '、'.join(shot['props'][:8]))

    # L3 声音设定
    l3 = []
    vmap = shot.get('voice') if isinstance(shot.get('voice'), dict) else {}
    if ref_audios:
        for j, _ap in enumerate(ref_audios, 1):
            owner = next((k for k, v in audio_map.items() if v == j), '')
            l3.append('@音频%d 是角色「%s」的声线参考，该角色说话时严格模仿此音频的音色、音高与音质。' % (j, owner or ''))
    speakers = _speaker_order(shot)
    for sp in speakers:
        vd = _s(vmap.get(sp), 60)
        a = None
        for ast in (shot.get('_assets_cache') or []):
            if ast.get('name') == sp:
                a = ast
                break
        avd = _s((a or {}).get('voice_desc'), 60)
        l3.append('角色「%s」声线：%s。' % (sp, vd or avd or '符合角色年龄与身份的自然人声'))
    l3.append('全员使用标准普通话对白，发音清晰、情绪饱满自然，口型与台词发音精准同步；未说话的角色嘴唇闭合、不出声。')

    # L4 三段式画面节奏
    b1 = _s(shot.get('beat1'), beats_cut) or _s(shot.get('visual_desc'), 260)
    b2 = _s(shot.get('beat2'), beats_cut) or _s(shot.get('summary'), 160)
    b3 = _s(shot.get('beat3'), beats_cut) or _s(shot.get('end_state'), 160)
    if eff_sec == 15:
        segs = [('0-4秒', b1), ('4-11秒', b2), ('11-15秒', b3)]
    else:
        segs = [('0-3.2秒', b1), ('3.2-8.8秒', b2), ('8.8-12秒', b3)]
    l4 = []
    if cam_txt := '，'.join(x for x in [_s(shot.get('shot_size'), 20), _s(shot.get('camera_move'), 30), _s(shot.get('lighting'), 40)] if x):
        l4.append('镜头语言：%s。' % cam_txt)
    if shot.get('prev_link') and compact < 2:
        l4.append('开场衔接：承接上一镜结尾状态（%s），人物站位与道具位置连续不跳变。' % _s(shot.get('prev_link'), 120))
    if _s(shot.get('visual_desc')):
        l4.append('画面主体描述：%s。' % _s(shot.get('visual_desc'), 180 if compact >= 2 else 320))
    for label_t, content in segs:
        l4.append('%s：%s。' % (label_t, content.rstrip('。')))
    if shot.get('end_state') and compact < 2:
        l4.append('结尾画面定格于：%s（与下一镜自然衔接）。' % _s(shot.get('end_state'), 100))

    # L5 台词原文与一致性要求
    l5 = []
    clean_lines = []
    for d in (shot.get('dialogues') or []):
        role = _s(d.get('role'), 30)
        txt = _s(d.get('text'))  # l1l5 保留台词原文不改字
        if role and txt:
            emo = _s(d.get('emotion'), 30)
            clean_lines.append('%s%s：%s' % (role, ('（%s）' % emo if emo else ''), txt))
    if clean_lines:
        l5.append('本镜台词原文如下（严格按此顺序与原文逐字说出，不改词、不增词、不漏词、不重复）：\n' + '\n'.join(clean_lines))
    else:
        l5.append('本镜无人物开口台词，所有角色嘴唇保持闭合，仅呈现动作表演、自然表情与环境音效。')

    if subtitle_on and clean_lines:
        l5.append('字幕要求：将上述每一句台词原文作为字幕依次显示在画面底部安全区，字幕文字与台词一字不差、不多字不漏字、不提前不滞后，角色开口同步出现、说完即隐去；采用白色字体配清晰细黑边，字体简洁易读，位置固定在底部安全区以避开人物面部；角色不说话时绝不出现字幕，也不出现任何标题、片名或说明文字。')
    else:
        l5.append('画面要求：全片画面干净，不生成任何字幕、文字、水印、logo 或屏幕叠字，仅保留纯净影像画面。')

    l5.append('一致性硬约束：全片统一画风【%s】，画幅比例 %s；所有角色五官长相、发型、服装与参考图及上述锁定描述完全一致，不随意换脸换装；道具造型不漂移，场景空间结构稳定；严格限定在本镜出场角色范围内，不擅自增加路人或多余人物；采用单一完整连续的电影级镜头画面，构图精致、光影自然、动作连贯。' % (style, ratio))
    if ov and compact < 3:
        l5.append('【补充要求】\n' + _s(ov, 240 if compact >= 1 else 700))
    if extra_txt and compact < 3:
        l5.append('注意：%s 为本镜出场角色，请严格保持其形象特征前后一致。' % '、'.join(extra_txt))

    parts = [
        '【一、人物关联与造型锁定】\n' + '\n'.join(l1),
        '【二、场景与道具关联】\n' + '\n'.join(l2),
        '【三、声音设定与口型】\n' + '\n'.join(l3),
        '【四、%d秒三段式画面节奏】\n' % eff_sec + '\n'.join(l4),
        '【五、台词原文与画面一致性要求】\n' + '\n'.join(l5),
    ]
    return '\n\n'.join(parts)


def compile_shot_prompt(shot: dict, project: dict, assets: list, engine_key: str,
                        engine_opts: dict = None, voice_samples: dict = None,
                        subtitle_enabled=None, for_preview: bool = False) -> dict:
    eng = ENGINE_MAP.get(engine_key)
    if not eng:
        return {'ok': False, 'msg': '未知引擎: %s' % engine_key, 'prompt': '', 'ref_images': []}
    opts = dict(engine_opts or {})
    if engine_key == 'rb' or engine_key == 'rb_intl':
        if opts.get('rb_model_id'):
            opts['supports_audio'] = False

    sel = select_refs(shot, assets, engine_key, opts, for_preview=for_preview)
    # 把资产库挂进 shot 浅拷贝供纯文字补位查外观/声线(不污染原 dict)
    sh = dict(shot)
    sh['_assets_cache'] = assets or []
    eff_sub = int(project.get('subtitle_enabled', 1) if subtitle_enabled is None else (subtitle_enabled or 0))
    subtitle_on = bool(eff_sub)

    limit = int(opts.get('prompt_limit') or eng['prompt_limit'])
    if engine_key == 'xcdh':
        limit = min(limit, 4800)
    # 目标 xcdh ≤3000 最佳: 尝试 compact 级别直到 ≤min(limit, 3000 优先) 且 hard limit 必达
    target_limit = min(limit, 3000) if engine_key == 'xcdh' else limit

    ref_audios, audio_map = [], {}
    if sel['ok']:
        # 即使缺图被 ignore_missing 放行也允许用音频; 若 sel['ok'] False 后面直接返回
        pass
    if sel['ok']:
        ref_audios, audio_map = select_audios(shot, engine_key, opts, voice_samples)

    chosen = ''
    for compact in (0, 1, 2, 3):
        if eng['format'] == 'six':
            txt = _six_prompt(sh, project, sel, ref_audios, audio_map, subtitle_on, limit, compact)
        else:
            txt = _l1l5_prompt(sh, project, sel, ref_audios, audio_map, subtitle_on, limit, compact, engine_key)
        chosen = txt
        if len(txt) <= (target_limit if compact < 3 else limit):
            if len(txt) <= target_limit or compact == 3:
                break
    if len(chosen) > limit:
        # 极端长文本硬保护: 在六段标题之前段落安全截断(不切断 <d> 或绑定句)
        cut = chosen[:limit]
        if eng['format'] == 'six' and ('overall_soundscape:' in cut):
            last_nl = cut.rfind('\n')
            if last_nl > limit // 2:
                cut = cut[:last_nl]
                # 确保被截掉的音景段补回
                idx_os = chosen.rfind('overall_soundscape:')
                if idx_os >= 0 and len(cut) + len(chosen[idx_os:]) + 2 <= limit:
                    cut = cut + '\n' + chosen[idx_os:]
            # 校验 <d> 配对
            if cut.count('<d>') != cut.count('</d>'):
                last_open = cut.rfind('<d>')
                last_close = cut.rfind('</d>')
                if last_open > last_close:
                    cut = cut[:last_open]
        chosen = cut[:limit]

    if eng['format'] == 'six' and sel['ok']:
        lint_problems = lint_six_prompt(chosen, len(sel['refs']), len(ref_audios))
        if lint_problems:
            return {
                'ok': False,
                'msg': '六段提示词自检未通过：%s' % '；'.join(lint_problems[:4]),
                'prompt': chosen, 'ref_images': sel['ref_images'],
                'ref_audios': ref_audios, 'warnings': sel['warnings'],
                'refs': sel['refs'],
                'missing': sel['missing'], 'missing_main': sel['missing_main'],
                'missing_other': sel.get('missing_other') or [],
                'unmatched': sel.get('unmatched') or [],
                'unmatched_main': sel.get('unmatched_main') or [],
                'unmatched_other': sel.get('unmatched_other') or [],
            }

    prompt_out = to_rb_tags(chosen) if eng['key'] in ('rb', 'rb_intl') else chosen
    return {
        'ok': sel['ok'], 'msg': sel['msg'], 'prompt': prompt_out,
        'ref_images': sel['ref_images'], 'ref_audios': ref_audios,
        'refs': sel['refs'],
        'ref_labels': sel['labels'],
        'audio_labels': ['@音频%d = %s 声线参考' % (v, k) for k, v in sorted(audio_map.items(), key=lambda kv: kv[1])],
        'missing': sel['missing'], 'missing_main': sel['missing_main'],
        'missing_other': sel.get('missing_other') or [],
        'unmatched': sel.get('unmatched') or [],
        'unmatched_main': sel.get('unmatched_main') or [],
        'unmatched_other': sel.get('unmatched_other') or [],
        'warnings': sel['warnings'], 'cropped': sel['cropped'],
        'est_seconds': eng['eff_seconds'], 'eff_seconds': eng['eff_seconds'],
        'format': eng['format'], 'subtitle_enabled': 1 if subtitle_on else 0,
        'prompt_len': len(prompt_out),
    }


def build_asset_image_prompt(asset: dict, variant: dict = None,
                             style_prompt: str = '', ratio: str = '9:16') -> str:
    style = _s(style_prompt, 300) or (manga_presets.PRESET_MAP.get('real') or {}).get('prompt', '')
    ratio = '16:9' if str(ratio) == '16:9' else '9:16'
    kind = asset.get('kind') or 'role'
    name = _s(asset.get('name'), 30)
    app = _s(asset.get('appearance'), 500)
    if kind == 'role':
        if variant:
            vname = _s(variant.get('name'), 40)
            vdesc = _s(variant.get('outfit_desc'), 300) or vname
            return ('角色造型变体参考图（图生图换装）。严格以参考图中的角色为同一人，五官、脸型、发型、发色、体型、年龄感与参考图完全一致，'
                    '只把服装与配饰更换为「%s：%s」，保持参考图的构图视角与人物比例，角色名：%s。'
                    '画风要求：%s。角色三视图: 正面全身 / 侧面45度全身 / 背面全身, 三个机位并排排在同一张图里, '
                    '三个机位必须是同一个人(脸型/发型/发色/服装/配色完全一致), 全身清晰完整入镜, 中性表情, '
                    '均匀柔和的影棚光线, 纯浅灰或纯色简洁背景。'
                    '只生成一张图片(三个机位排在同一张图里), 不要拆成多张图, 不要多给备选版本, '
                    '不要文字不要水印不要边框不要其他人物。' % (vname, vdesc, name, style))
        return ('角色定妆主参考图（文生图）。角色名「%s」，角色外观设定：%s。'
                '画风要求：%s。画面比例 %s。单人全身正面自然站姿定妆照，人物完整入镜居中，五官清晰、发型发色准确、服装层次完整，'
                '角色三视图: 正面全身 / 侧面45度全身 / 背面全身, 三个机位并排排在同一张图里, '
                '三个机位必须是同一个人(脸型/发型/发色/体型/服装/配色完全一致), 全身清晰完整入镜, 中性表情, '
                '均匀柔和的影棚光线, 纯浅灰或纯色简洁背景。'
                '只生成一张图片(三个机位排在同一张图里), 不要拆成多张图, 不要多给备选版本, '
                '不要文字不要水印不要边框不要其他人物。' % (name, app, style, ratio))
    if kind == 'scene':
        return ('纯环境空镜场景设定参考图。场景名称「%s」，场景设定：%s。画风要求：%s。画面比例 %s。'
                '广角全景展示完整空间结构、建筑风格、时代特征、主色调与光影氛围，画面中保持无人空镜状态、不出现人物，'
                '单张完整场景构图，非多宫格非分镜拼版，无招牌大字无水印文字。' % (name, app, style, ratio))
    return ('道具单品设定参考图。道具名称「%s」，道具外观设定：%s。画风要求：%s。画面比例 %s。'
            '单件道具居中特写展示，形状、材质、颜色、磨损与纹理细节清晰准确，干净纯色背景、柔和均匀打光，'
            '单件单幅完整构图，非多宫格非多视角拼版，无水印文字。' % (name, app, style, ratio))


def build_doubao_asset_instruction(chunk_text, known_assets: list, ratio: str = '9:16',
                                   seg_no: int = 0, seg_total: int = 0) -> str:
    # 2026-12-25(第五十七批): 调用方传的是**分片字典**
    #   {'char_start':0,'char_end':15,'text':'剧本正文...'} —— 之前直接 _s(dict)
    #   会把整个字典的字面量塞进提示词, 豆包只看到 "{'char_start': 0, ...}" 这种壳,
    #   看不到真正的剧本正文(用户实测: 只归纳出 1 个角色)。这里统一取真文本,
    #   str / dict 两种入参都兼容, 顺便把"第几段"告诉模型。
    seg = chunk_text if isinstance(chunk_text, dict) else {}
    body = str(seg.get('text') or '').strip() if seg else str(chunk_text or '').strip()
    if not body:
        body = str(chunk_text or '').strip()
    known_txt = []
    for a in (known_assets or [])[:120]:
        al = ('/别名:' + '/'.join(a.get('aliases') or [])[:3]) if a.get('aliases') else ''
        known_txt.append('%s:%s%s' % ({'role': '角色', 'scene': '场景', 'prop': '道具'}.get(a.get('kind'), '角色'),
                                      a.get('name'), al))
    known_block = ('\n【已收录资产清单（同一人/同一物请沿用相同名字，不要换近义词重复新建）】\n' + '、'.join(known_txt)) if known_txt else ''
    if int(seg_total or 0) > 1:
        seg_label = ('【剧本原文（全剧第 %d/%d 段 · 第 %s-%s 字；这是全剧剧本的一段，'
                     '请通读本段全部内容，只归纳本段真实出现过的资产）】'
                     % (int(seg_no or 1), int(seg_total),
                        seg.get('char_start', 0), seg.get('char_end', 0)))
    else:
        seg_label = '【剧本原文（务必通读全文，不要只看开头）】'
    return '\n'.join([
        '你是专业短剧/漫剧选角与美术统筹。请通读下面这段剧本原文，完整归纳其中出场的【角色】【场景】【关键道具】，用于后续给每个资产生成参考图与绑定分镜。',
        known_block,
        '',
        seg_label,
        _s(body, 14000),
        '',
        '【输出硬要求】',
        '1. 只输出一个 JSON 对象本身，不要输出 markdown 代码围栏(```)，不要输出任何解释、前言或后记。结构严格为：',
        '{"roles":[{"name":"角色名","aliases":["别名1"],"appearance":"外观描述","voice_desc":"声线描述"}],"scenes":[{"name":"场景名","appearance":"环境描述"}],"props":[{"name":"道具名","appearance":"外观描述"}]}',
        '2. roles：收录所有有名字、有台词或有重要动作戏份的角色（含反派、配角、长辈、主角团；一次性无名路人甲可不收，但反复出现或有名字角色必须收全）。',
        '   - 逐句扫读原文：原文里出现过的**每一个名字**（人物名/昵称/称呼，例如"甲和乙的故事"里的甲和乙都要列出来）都必须出现在 roles 里，一个都不能漏；宁可多列也不要漏列。',
        '   - 同一个人被换了称呼，就放进 aliases，不要拆成两个人。',
        '   - name：用剧本中最常用、最正式的名字（2~6字中文名优先，不要带「主角」「反派」等前缀，不要带@符号）。',
        '   - aliases：原文中对该角色的称呼、小名、尊称、外号（数组，没有则空数组[]），不要与 name 重复。',
        '   - appearance：供 AI 画定妆照的具象外观描述（性别、年龄段、脸型五官特征、发型发色、体型、日常标志性服装颜色款式、气质），80~200字；原文没写的可合理补全为符合身份的具体视觉细节，不要写抽象性格词堆砌。',
        '   - voice_desc：供配音/声线锁定的声线档案（如「清澈少年音，音调偏高，语速偏快」「低沉磁性男中音，语速沉稳」「温婉女声，音色柔和偏亮」），20~60字。',
        '3. scenes：收录反复出现或重要戏份发生的具体地点场景（如「林家客厅」「教室」「医院走廊」），不要收「回忆里」「梦中」等抽象词；appearance 写清时代、室内/室外、空间布局、关键陈设、主色调与典型光线（60~150字）。',
        '4. props：收录推动剧情、反复出现或具有辨识度的关键道具（如「玉佩」「智能手机」「黑色公文包」），appearance 写清材质、颜色、形状、尺寸与特殊纹路（30~100字）。普通随手物品不要滥收（控制在 20 个以内）。',
        '5. 所有字段值内部不要出现换行符与未转义双引号，确保 JSON 可直接被程序解析。',
        '6. 严禁输出剧本正文、续写、解说或任何解释；你的**唯一**输出就是上面那个 JSON 对象。'
        '若原文信息很少，就按原文真实出现的信息如实归纳，不要编造剧情，更不要把原文当小说接着往下写。',
    ]).strip()


def _asset_bible(assets: list) -> str:
    lines = []
    for a in (assets or [])[:160]:
        kind_cn = {'role': '角色', 'scene': '场景', 'prop': '道具'}.get(a.get('kind'), '资产')
        seg = '%s「%s」' % (kind_cn, a.get('name'))
        if a.get('aliases'):
            seg += '(别名:%s)' % '/'.join(a['aliases'][:5])
        if a.get('kind') == 'role' and a.get('voice_desc'):
            seg += '[声线:%s]' % _s(a['voice_desc'], 60)
        if a.get('variants'):
            vnames = ['%s(%s)' % (v.get('name'), _s(v.get('outfit_desc'), 30)) for v in a['variants'][:12]]
            seg += '[已有造型变体:%s]' % '、'.join(vnames)
        lines.append(seg)
    return '\n'.join(lines) if lines else '（尚未建立资产库，可在 new_assets 中补充本批新出现的命名角色/场景/道具）'


def build_doubao_sb_instruction(batch_text: str, project: dict, assets: list,
                                pre_summary: str = '', last_ending: str = '',
                                last_shots: list = None, instruction: str = '',
                                retry_fix: str = '', batch_no: int = 1, total_batches: int = 1) -> str:
    ratio = project.get('ratio') if project.get('ratio') in ('9:16', '16:9') else '9:16'
    style = str(project.get('style_prompt') or '').strip() or (
        (manga_presets.PRESET_MAP.get(project.get('style_key') or 'real') or {}).get('prompt') or '')
    ls_lines = []
    for s in (last_shots or [])[-3:]:
        if isinstance(s, dict):
            ls_lines.append('- %s：%s' % (_s(s.get('title'), 40), _s(s.get('summary'), 120)))
    last_shots_txt = '\n'.join(ls_lines) if ls_lines else '（本批为开篇，前面没有其他分镜）'

    out = [
        '你是资深短剧/漫剧分镜导演。请把下面这段剧本原文拆成【固定 15 秒一镜】的连续分镜脚本（本次是第 %d/%d 批）。' % (batch_no, total_batches),
        '【画风与画幅】画风：%s；画幅：%s（%s）。' % (style, ratio, '竖屏' if ratio == '9:16' else '横屏'),
        '',
        '【全剧资产圣经（人物/场景/道具名字以此为准，分镜里直接引用这些名字）】',
        _asset_bible(assets),
        '',
        '【前文滚动剧情摘要】',
        _s(pre_summary, 900) or '（暂无，本批靠近开篇）',
        '【上一镜结尾画面状态 last_ending】',
        _s(last_ending, 300) or '（无，本批为第一段开场）',
        '【最近已拆分镜标题与摘要（保持镜头衔接，不要重复已拍过的剧情）】',
        last_shots_txt,
        '',
        '【本批要拆的剧本原文（一字不落地覆盖完本批所有剧情，不要漏掉后半段！）】',
        _s(batch_text, 15000),
        '',
    ]
    if instruction and instruction.strip():
        out += ['【导演额外要求（必须满足）】', _s(instruction, 800), '']
    out += [
        '【分镜硬规则（违反任何一条都需重写）】',
        '1. duration 必须恒等于数字 15！每个分镜严格 15 秒，绝对不要写 5/8/10/12/20/30 等其他秒数。本批正文全部覆盖完毕需要几镜就拆几镜（一般 1500 字原文约拆 6~12 镜）。',
        '2. 台词量与 15 秒匹配：单镜所有角色台词总字数建议 35~60 个汉字（15 秒正常语速约 60 字上限），台词多的剧情拆到下一镜继续说，不要硬塞超长独白；动作戏台词可更少。',
        '3. 名字与绑定：cast、speakers、scene、props、outfits、voice、dialogues.role 里只写上面【全剧资产圣经】里的角色/场景/道具名字（新出现的可写新名字并同步放进 new_assets）。绝对禁止写「@图片1」「@图片2」或任何 @图片数字 编号！',
        '4. cast 包含本镜所有出场角色（含不说话但在场的角色）；speakers 只放本镜开口说话的角色（不含「旁白」）；旁白台词放在 dialogues 里且 role 写「旁白」，旁白角色不要放进 speakers 和 cast。',
        '5. outfits 是对象字典：键为角色名，值为该角色本镜穿的服装/造型简述（若换装、受伤、淋雨、正装等写清；若正好对应【已有造型变体】，值直接写该变体的名字，便于程序自动匹配变体图）。voice 是对象字典：键为说话角色名，值为声线/语气补充（可空对象{}）。',
        '6. scene 写本镜主场景名（字符串，可写资产名，若有明显时段变化可写「场景名·夜晚」）；props 写本镜关键道具名数组（没有则[]）。',
        '7. 15 秒三段节奏必须具体可拍：beat1 写 0-4 秒画面动作/表情/镜头运动，beat2 写 4-11 秒冲突推进与台词表演动作，beat3 写 11-15 秒高潮反应与收尾钩子。同时填好 shot_size(景别如中景/特写/全景)、camera_move(运镜如推镜/跟拍/固定/摇镜)、lighting(光线氛围)。',
        '8. dialogues 数组每项为 {"role":"角色名或旁白","text":"台词原文（保留原文措辞，不要加引号）","emotion":"情绪语气如愤怒/哽咽/平静"}。口型与动作描述中不要直接引用引号大段重复台词。',
        '9. end_state 写本镜最后一帧的精确人物站位/姿态/表情/关键道具位置（供下一镜 prev_link 承接）；prev_link 写本镜如何承接上一镜的 end_state（全剧第一镜写「开篇定场镜头」）。',
        '10. 同一批内剧情严格按原文先后顺序推进，镜头之间动作连贯，不跳跃、不倒叙、不把整段对话压进一镜。',
        '',
        '【只输出 JSON，不要 markdown 围栏，不要任何解释】',
        '{"shots":[{"title":"镜头小标题(≤16字)","summary":"本镜一句话剧情摘要(≤60字)","visual_desc":"整体画面视觉描述(80~180字)","shot_size":"中景","camera_move":"缓慢推镜","lighting":"暖色台灯光","beat1":"0-4秒具体动作画面","beat2":"4-11秒具体动作画面","beat3":"11-15秒具体动作画面","duration":15,"cast":["小刘"],"speakers":["小刘"],"scene":"林家客厅","props":["玉佩"],"outfits":{"小刘":"校服"},"voice":{"小刘":"略带颤抖"},"dialogues":[{"role":"小刘","text":"你为什么要瞒着我？","emotion":"压抑愤怒"}],"end_state":"小刘握紧玉佩转身背对镜头","prev_link":"承接上一镜小刘推门而入的瞬间"}],"summary_update":"覆盖前情+本批关键剧情推进的滚动摘要(150~280字)","new_assets":[{"kind":"role或scene或prop","name":"新出现的名字","appearance":"外观描述","voice_desc":"角色声线(非角色可空)"}]}',
    ]
    if retry_fix and retry_fix.strip():
        out += ['', '【上次输出失败纠错指令（本次必须严格遵守，修复后重新输出完整 JSON）】', _s(retry_fix, 800)]
    return '\n'.join(out)


def extract_json_obj(text: str) -> dict:
    t = str(text or '').strip().lstrip('\ufeff')
    if not t:
        raise ValueError('返回内容为空')
    fence = re.search(r'```(?:json)?\s*([\s\S]*?)```', t, re.I)
    candidates = []
    if fence and '{' in fence.group(1):
        candidates.append(fence.group(1).strip())
    candidates.append(t)
    last_err = None
    for cand in candidates:
        start = cand.find('{')
        if start < 0:
            continue
        tail = cand[start:]
        variants = [tail]
        end = tail.rfind('}')
        if end > 0:
            variants.append(tail[:end + 1])
        for v in variants:
            for fix in (False, True):
                vv = re.sub(r',\s*([}\]])', r'\1', v) if fix else v
                try:
                    obj, _ = json.JSONDecoder().raw_decode(vv)
                    if isinstance(obj, dict):
                        return obj
                except Exception as e:  # noqa: BLE001
                    last_err = e
    raise ValueError('未能从返回内容中解析出完整 JSON（可能被截断或格式不符）：%s' % str(last_err or '')[:100])


def parse_storyboard_json(text: str) -> dict:
    obj = extract_json_obj(text)
    shots = obj.get('shots')
    if not isinstance(shots, list) or not shots:
        raise ValueError('JSON 中 shots 为空或不是数组')
    valid = [s for s in shots if isinstance(s, dict) and (_s(s.get('visual_desc')) or _s(s.get('beat1')) or _s(s.get('summary')) or s.get('dialogues'))]
    if not valid:
        raise ValueError('shots 内没有有效分镜对象')
    for s in valid:
        s['duration'] = SHOT_DURATION
    na = obj.get('new_assets') if isinstance(obj.get('new_assets'), list) else []
    na_clean = []
    for x in na:
        if not isinstance(x, dict):
            continue
        nm = _s(x.get('name'), 30).lstrip('@')
        if not nm:
            continue
        kind = x.get('kind') if x.get('kind') in ('role', 'scene', 'prop') else 'role'
        na_clean.append({'kind': kind, 'name': nm, 'appearance': _s(x.get('appearance'), 500),
                         'voice_desc': _s(x.get('voice_desc'), 200) if kind == 'role' else ''})
    return {
        'shots': valid,
        'summary_update': _s(obj.get('summary_update'), 2000),
        'new_assets': na_clean[:40],
    }


def parse_assets_json(text: str) -> dict:
    obj = extract_json_obj(text)
    out = {'roles': [], 'scenes': [], 'props': []}
    key_map = (('roles', 'role'), ('scenes', 'scene'), ('props', 'prop'))
    for k, kind in key_map:
        arr = obj.get(k) if isinstance(obj.get(k), list) else []
        for x in arr:
            if isinstance(x, str):
                nm, al, ap, vd = _s(x, 30), [], '', ''
            elif isinstance(x, dict):
                nm = _s(x.get('name'), 30).lstrip('@')
                raw_al = x.get('aliases') if isinstance(x.get('aliases'), list) else []
                al = [_s(a, 20).lstrip('@') for a in raw_al if _s(a, 20)][:12]
                ap = _s(x.get('appearance'), 600)
                vd = _s(x.get('voice_desc'), 200) if kind == 'role' else ''
            else:
                continue
            if not nm:
                continue
            item = {'name': nm, 'aliases': al, 'appearance': ap, 'voice_desc': vd}
            if kind == 'role':
                out['roles'].append(item)
            else:
                out[k].append({'name': nm, 'appearance': ap})
    return out
