"""把每个 op 用几种畸形 payload 打一遍, 抓 Python 层的异常。

dispatch 会把异常包成 {ok:false, error:...} 返回 —— 业务错误是中文句子,
Python 异常会露出 "TypeError: ..." 这类字样。这里只认后者。

用法: python3 -m app.fsg.check_fuzz
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

PY_EXC = re.compile(
    r'^(TypeError|ValueError|AttributeError|KeyError|IndexError|NameError|'
    r'ZeroDivisionError|UnboundLocalError|RecursionError|StopIteration|'
    r'OverflowError|UnicodeDecodeError|UnicodeEncodeError|AssertionError|'
    r'json\.decoder\.JSONDecodeError|ModuleNotFoundError|ImportError|'
    r'OSError|IOError|PermissionError|FileNotFoundError)\b'
    r'|^the JSON object must be |^unsupported operand type|^invalid literal for int'
    r'|^cannot access local variable|^NoneType|^dict|^list|^str '
    r'|^int\(\)|^object of type|^argument of type')

# 这些 op 要真账号 / 真网络 / 真浏览器 —— 在打包机(GH Actions Windows runner)上
# 会挂住(浏览器登录等待 180s、requests 无超时), 不能进自动门禁。
# 它们由 app/fsg/CHECKLIST.md 的实机联调清单覆盖。
SKIP_OPS = frozenset((
    # 浏览器 / 扫码登录
    'session.start', 'session.login_wait', 'session.import', 'session.state',
    'session.close', 'session.close_all',
    # 联网
    'proxy.fetch', 'proxy.balance', 'proxy.test', 'proxy.acquire',
    'wm.remote', 'wm.publish', 'office.download', 'transcript.download',
    'transcript.parse_url', 'transcript.extract', 'lc.register_channel',
    'lc.audio_fingerprint', 'lc.model_sync', 'comfy.check', 'comfy.submit',
    'comfy.history', 'comfy.inspect', 'comfy.cancel', 'comfy.enhance_task',
    'comfy.read_workflow', 'comfy.prepare_graph', 'comfy.prepare_h3_prompt',
    'comfy.enhance_result', 'canvas.enhance_result', 'canvas.copy_result',
    'canvas.upscale_saved',
    # 要真账号才能跑
    'video.submit', 'image.submit', 'canvas.exec', 'chat.send', 'chat.upload',
    'script.send', 'reference.upload', 'material.confirm',
    'story.organize', 'story.generate_storyboard', 'story.studio.generate_image',
    'story.studio.generate_all_images', 'story.studio.export_package',
    'studio.extract', 'studio.generate_image', 'studio.gen_image',
    'studio.asset.generate', 'studio.match', 'studio.redesign',
    'h3.rewrite', 'batch.import', 'voice.check', 'voice.generate', 'voice.poll',
    # 要真浏览器/真网络(会起 Chrome / 拉豆包) —— 打包机上不能跑
    'task.poll', 'video.rescue_send', 'office.confirm', 'office.action_bar',
    # 元操作(不随 payload 变): 自检/诊断包
    'selfcheck', 'fsg.diagnostics', 'fsg.log_tail',
))


PAYLOADS = [
    '{}',
    '{"id":"not-an-int"}',
    '{"id":-1,"story_id":-1,"task_id":-1,"account_id":-1,"lib_id":-1,'
    '"queue_id":-1,"scene_id":-1}',
    '{"id":999999,"story_id":999999,"task_id":999999,"account_id":999999,'
    '"lib_id":999999,"queue_id":999999,"scene_id":999999}',
    '{"id":[],"story_id":{},"prompt":[],"name":{},"text":{},"path":[]}',
    '{"id":1,"story_id":1,"task_id":1,"asset":{},"shots":[],"scenes":[],'
    '"asset_ids":[],"config":{}}',
    '{"cookie":"x","reply":"x","text":"x","prompt":"x","name":"x",'
    '"path":"/tmp/fsg-fuzz-missing","file_path":"/tmp/fsg-fuzz-missing"}',
    '{"fn":"emitVideoEvent","args":[1,"fuzz"]}',
    '{"fn":"nonexistentFn","args":[]}',
    '{"module":"nonexistent","fn":"x"}',
    'not json at all',
    '[]',
    '"str"',
    '123',
    'null',
]


def main():
    from . import api
    bad = []
    n = 0
    skipped = 0
    # 门禁会写库(comfy.enhance_task / canvas.bind_enhancement 建行)——
    # 用临时数据目录, 别把用户的画布任务列表搞出一堆幽灵任务。
    import os
    import tempfile
    sandbox = tempfile.mkdtemp(prefix='fsg-fuzz-')
    old_dir = os.environ.get('FSG_DATA_DIR')
    os.environ['FSG_DATA_DIR'] = sandbox
    try:
        from . import db as _db
        _db._conn = None
    except Exception:
        pass
    try:
        for op in sorted(api.OPS):
            if op in SKIP_OPS:
                skipped += 1
                continue
            for payload in PAYLOADS:
                n += 1
                try:
                    r = api.dispatch(op, payload)
                except Exception as e:
                    bad.append((op, payload[:40], '抛到外面: %r' % (e,)))
                    continue
                if not isinstance(r, dict):
                    bad.append((op, payload[:40], '返回不是 dict: %r' % (r,)))
                    continue
                if r.get('ok') is False:
                    err = str(r.get('error') or '')
                    if PY_EXC.match(err):
                        bad.append((op, payload[:40], err[:160]))
    finally:
        if old_dir is None:
            os.environ.pop('FSG_DATA_DIR', None)
        else:
            os.environ['FSG_DATA_DIR'] = old_dir
        try:
            from . import db as _db
            _db._conn = None
        except Exception:
            pass
        import shutil
        shutil.rmtree(sandbox, ignore_errors=True)
    if bad:
        print('畸形 payload 打出 Python 异常 %d 处:' % len(bad))
        seen = set()
        for op, p, why in bad:
            k = (op, why[:40])
            if k in seen:
                continue
            seen.add(k)
            print('  %-26s %-42s %s' % (op, p, why))
        return 1
    print('畸形 payload 全程无 Python 异常: %d op × %d payload = %d 次'
          % (len(api.OPS) - skipped, len(PAYLOADS), n))
    print('  (跳过 %d 个需真账号/真网络/真浏览器的 op, 见实机联调清单)' % skipped)
    return 0


if __name__ == '__main__':
    sys.exit(main())
