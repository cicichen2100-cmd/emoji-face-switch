"""Request one expression at a time, then assemble a 12.2 second emoji relay."""

import argparse
from bisect import bisect_right
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image, ImageFilter, ImageOps


FPS, FRAMES = 30, 366
W, H = 720, 1280
CUTS = (34, 90, 145, 201, 256, 311)
ROWS = (.203, .306, .408, .514, .624, .730)
SHEET = Path(__file__).resolve().parents[1] / 'assets' / 'faces.png'
EDIT = (
    ('开怀大笑', '笑到双眼弯成月牙，脸颊高高顶起，嘴角向两侧大幅扬起，嘴巴张开大笑，按本人年龄自然露齿。'),
    ('气鼓鼓', '两侧眉头用力向中间压低，眉心蹙成明显的 V 形，目光直盯镜头，双颊鼓起，双唇紧闭，嘴角用力向下撇。保持原肤色。'),
    ('翻白眼', '头不动，两眼同时往上方看，虹膜上缘被上眼睑遮住，下方露眼白。瞳孔清楚、有焦点，嘴唇抿平。'),
    ('大吃一惊', '双眉高高扬起，两眼猛地睁圆，嘴巴大张成清晰的竖向 O 形，像突然被吓了一跳。双手保持原处。'),
    ('眨眼吐舌', '画面左边的眼睛用力闭紧，另一眼明显睁大，咧嘴笑，舌头俏皮地伸出下唇外，舌尖完整可见。'),
    ('委屈含泪', '眉头内侧明显向上收拢，双眼直视镜头，下眼睑蓄满亮晶晶的泪水，嘴角大幅下垂，下唇向前噘起，快哭出来了。'),
)


KINDS = {'person': '人物', 'cat': '猫咪', 'dog': '狗狗', 'pet': '宠物'}
CAT = (
    '双眼开心地眯成两道弧线，胡须垫鼓起，胡须扇形展开，张嘴欢快地喵叫。',
    '双耳明显向两侧压平呈飞机耳，眼睛眯窄，目光锐利，胡须收拢，鼻口紧绷，闭嘴气鼓鼓，不龇牙。',
    '头不动，两眼一起瞟向正上方，眼睑半垂，嘴闭紧，保留猫的瞳孔形状和虹膜颜色。',
    '两耳警觉朝前，双眼一下睁得滚圆，胡须前伸，嘴巴惊讶地张开，像突然听到响声。',
    '画面左眼完全眨闭，另一眼睁圆，嘴缝间明显伸出一截粉色猫舌，舌尖清楚可见。',
    '眼神直接对着镜头，双眼水润有亮光，耳朵向两旁垂下，胡须耷拉，嘴紧闭，像可怜巴巴地求抱。',
)
DOG = (
    '双眼眯成笑眼，口角向后舒展，大张嘴快乐地喘气，舌头放松地搭出下齿前方。',
    '耳根紧向后收，双眼眯窄盯住镜头，吻部明显收紧，嘴巴紧闭，一副生闷气的样子，不龇牙。',
    '头保持原位，双眼向上瞟，嘴巴合拢，眼白只露出自然的一点，显得很无奈。',
    '两侧耳根猛地提起，眼睛睁得滚圆，嘴巴突然张开，舌头留在嘴里，像听见零食袋响。垂耳仍保持下垂。',
    '画面左眼完全眨闭，另一眼睁圆，嘴巴合拢，舌尖从一侧嘴角明显探出。',
    '直视镜头，内眼角上方明显提起，耳根后贴，眼睛水汪汪地反光，嘴轻轻合上，神情特别委屈。',
)
PET = (
    '眼神明亮，眼睑愉快地眯起，耳朵舒展或喙张开，像兴奋地打招呼。',
    '目光明显收紧，口部紧闭，耳朵向后收或头羽蓬起，表现气鼓鼓。',
    '视线尽量上移，口部放松，像在无语地望天。眼球活动受限时只改变注意的方向。',
    '眼睛突然睁圆，耳朵或冠羽警觉地竖起，嘴或喙惊讶地张开。',
    '能眨眼则单眼明显眨闭，能自然吐舌才露出舌尖。否则用一侧耳朵、须或头羽的明显动作表现俏皮。',
    '目光柔软，眼内泛出水润的亮光，口部收住，原有耳朵或头羽明显垂下，显得委屈。',
)
PET_ACTIONS = {'cat': CAT, 'dog': DOG, 'pet': PET}
PET_LABELS = ('开心', '气鼓鼓', '眼珠上翻', '吃惊', '调皮', '委屈巴巴')


def request(n, person, kind='person'):
    if kind in PET_ACTIONS:
        action = PET_ACTIONS[kind][n-1]
        intensity = ('在该物种正常的活动范围内把表情做得鲜明，只使用原本具有的器官。' if n == 3 else
                     '抓住表情幅度最大的瞬间，缩小到手机屏幕也能一眼看懂。动作符合该物种，只使用原本具有的器官。')
        prompt = (
            f'以图1原照作局部表情编辑，只改变{person}的表情。{action}{intensity}'
            '保留同一只动物的物种、体型、头身比例、左右花纹、眼色、耳形、鼻口或喙的形状、'
            '毛发或羽鳞细节、项圈和配饰。固定头部位置、朝向、身体姿势、爪尾、背景和其他主体。'
            '保持真实光影、原照片画幅与取景。不要添加人眉、人牙、人手、卡通泪滴、贴纸、文字或拼图。'
            '只输出一张完整照片。'
        )
        return dict(id=n, expression=PET_LABELS[n-1], prompt=prompt)

    name, action = EDIT[n-1]
    intensity = ('表情鲜明，' if n == 3 else '像抓拍到情绪最强烈的瞬间，表情夸张鲜明，缩小到手机屏幕也能一眼看懂。')
    prompt = (
        f'以图1原照作局部表情编辑，只改变{person}的面部表情。{action}{intensity}'
        '符合原照的年龄、五官比例和真实肌肉运动。保留本人身份、脸型、皮肤纹理、'
        '头发和配饰。锁定头部朝向、角度和大小，保留手指与脸的遮挡关系、姿势、衣物、'
        '其他人、背景和光影。保持输入照片画幅与取景，输出一张完整照片。'
        '不要换人、美颜、放大眼球、增加手、添加表情贴纸、文字、边框或拼图。'
    )
    return dict(id=n, expression=name, prompt=prompt)


def parse_face(value):
    try:
        cx, cy, w, h = map(float, value.split(','))
    except ValueError:
        raise ValueError('--face 格式为 cx,cy,w,h') from None
    if not (0 < w <= 1 and 0 < h <= 1 and w/2 <= cx <= 1-w/2 and h/2 <= cy <= 1-h/2):
        raise ValueError('脸框须完整落在原图内，坐标按原图宽高归一化。')
    return [cx, cy, w, h]


def read(path):
    with Image.open(path) as file:
        if getattr(file, 'is_animated', False):
            raise ValueError('请传单张静态照片。')
        return ImageOps.exif_transpose(file).convert('RGB')


def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as file:
        for block in iter(lambda: file.read(1024*1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def save_copy(path, dest):
    # Some hosts overwrite the same download filename for every result.
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        staged = Path(temp) / 'input'
        shutil.copyfile(path, staged)
        staged.replace(dest)


def write_json(path, data):
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / 'state'
        staged.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        staged.replace(path)


def layout(size, box):
    """Use a single framing for all seven photos, including off-centre faces."""
    w, h = size
    cx, cy, fw, fh = box or (.5, .365, .0, .0)
    scale = max(W/w, H/h)
    if box:
        scale = min(scale, .82*W/(fw*w), .64*H/(fh*h))
    sw, sh = max(1, round(w*scale)), max(1, round(h*scale))

    def offset(frame, photo, focus, target):
        if photo <= frame:
            return (frame-photo)//2
        return min(0, max(frame-photo, round(target*frame-focus*photo)))

    x, y = offset(W, sw, cx, .51), offset(H, sh, cy, .365)
    face = (cx*sw+x, cy*sh+y, fw*sw, fh*sh) if box else (.51*W, .365*H, .40*W, .24*H)
    return (sw, sh, x, y), face


def frame_photo(photo, geometry, backdrop):
    sw, sh, x, y = geometry
    base = backdrop.copy() if backdrop is not None else Image.new('RGB', (W, H))
    # Avoid allocating a huge intermediate image for a panoramic original.
    sx, sy = photo.width/sw, photo.height/sh
    box = (max(0, -x)*sx, max(0, -y)*sy,
           min(photo.width, (W-x)*sx), min(photo.height, (H-y)*sy))
    part = photo.resize((min(sw, W), min(sh, H)), Image.Resampling.LANCZOS, box=box)
    base.paste(part, (max(0, x), max(0, y)))
    return base


def rail(face):
    cx, cy, fw, fh = face
    left, right = cx-fw/2, W-cx-fw/2
    mirror = left < .22*W and right > left
    margin = right if mirror else left
    size = round(min(.176*W, max(.090*W, .90*margin)))
    start = min(.135*W, max(size/2+3, margin*.5))
    start = W-start if mirror else start
    tx = max(size/2, min(W-size/2, cx))
    ty = min(H-size/2, cy+.59*fh)
    return size, start, tx, ty


def frames(plates, face):
    size, start, tx, ty = rail(face)
    with Image.open(SHEET) as file:
        sheet = file.convert('RGBA')
    unit = sheet.height
    if sheet.width != 6*unit:
        raise ValueError('表情贴纸文件尺寸错误。')
    icons = [sheet.crop((i*unit, 0, (i+1)*unit, unit)).resize(
        (size, size), Image.Resampling.LANCZOS) for i in range(6)]
    _, cy, _, fh = face
    # The reference paths are straight. For a low face, curve the top
    # stickers around eye level without making them stop partway along.
    eye = cy-.10*fh
    powers = []
    for row in ROWS:
        crossing = (eye-row*H)/(ty-row*H) if row*H < eye < ty else 0.
        powers.append(1 + 3*max(0., crossing-.46))
    for f in range(FRAMES):
        active = bisect_right(CUTS, f)
        canvas = plates[active].copy()
        # Waiting stickers keep their rows. The leading sticker travels on top.
        for i in range(5, active-1, -1):
            first = CUTS[i-1] if i else 0
            t = max(0, (f-first)/(CUTS[i]-first-1))
            y = ROWS[i]*H*(1-t) + ty*t
            x = start + (tx-start)*t**powers[i]
            canvas.paste(icons[i], (round(x-size/2), round(y-size/2)), icons[i])
        yield canvas


def encode(files, box, audio, out):
    ff = shutil.which('ffmpeg')
    if not ff:
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
    original = read(files[0])
    geometry, face = layout(original.size, box)
    backdrop = None
    if geometry[0] < W or geometry[1] < H:
        backdrop = ImageOps.fit(original, (W, H)).filter(ImageFilter.GaussianBlur(36))
    plates = [frame_photo(original, geometry, backdrop)]
    plates.extend(frame_photo(read(p), geometry, backdrop) for p in files[1:])
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        video = Path(temp) / 'relay.mp4'
        cmd = [ff, '-nostdin', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
               '-s', f'{W}x{H}', '-r', str(FPS), '-i', 'pipe:0']
        if audio:
            cmd += ['-protocol_whitelist', 'file,pipe', '-i', str(audio), '-map', '0:v:0',
                    '-map', '1:a:0', '-af', f'atrim=duration={FRAMES/FPS},asetpts=PTS-STARTPTS',
                    '-c:a', 'aac', '-b:a', '160k']
        else:
            cmd += ['-an']
        cmd += ['-map_metadata', '-1', '-c:v', 'libx264', '-crf', '16', '-preset', 'veryfast',
                '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            with proc.stdin:
                for frame in frames(plates, face):
                    proc.stdin.write(frame.tobytes())
            if proc.wait():
                raise RuntimeError('FFmpeg 合成失败，请检查编码器及可选音轨。')
        video.replace(out)


def run(args):
    root = args.job.resolve()
    work, out = root / 'work', root / 'outputs' / 'final.mp4'
    work.mkdir(parents=True, exist_ok=True)
    source, state_path, receipt = work/'original.img', work/'state.json', work/'done.json'
    face = parse_face(args.face) if args.face else None
    if not state_path.exists():
        if not args.source or out.exists():
            raise ValueError('首次运行请给出 --source 原照和新的 --job 目录。')
        kind = args.kind or 'person'
        state = dict(size=read(args.source).size, face=face, kind=kind, style='original',
                     subject=args.subject or ('画面中的主要' + KINDS[kind]))
        save_copy(args.source, source)
        state['source_hash'] = digest(source)
        write_json(state_path, state)
    state = json.loads(state_path.read_text(encoding='utf-8'))
    # Original single-photo jobs predate the pet selector. Keep their saved slots.
    if 'person' in state:
        state.update(kind='person', subject=state['person'], style='original')
    if state.get('style') != 'original':
        if any(work.glob('look-*.img')) or out.exists():
            raise ValueError('旧任务使用了不同的构图。请用新 --job 和图1直接生成六种表情。')
        # An interrupted two-step job with no expressions can resume from image 1.
        state.update(size=read(source).size, style='original', face=face)
        state.pop('base_hash', None)
    if (digest(source) != state['source_hash'] or (args.source and digest(args.source) != state['source_hash'])
            or (face and state['face'] and face != state['face'])
            or (args.kind and args.kind != state['kind'])
            or (args.subject and args.subject != state['subject'])):
        raise ValueError('原照、主角或脸框发生变化，请用新 --job，避免串图。')
    if face:
        state['face'] = face
    state.pop('eyes', None)  # Previous jobs may still hold an obsolete eye crop.
    slots = {i: work/f'look-{i}.img' for i in range(1, 7)}
    keys = {0: state['source_hash']}
    keys.update({i: digest(path) for i, path in slots.items() if path.is_file()})

    # A previous invocation may have stopped between saving a photo and updating state.
    checkpoint = state.get('awaiting_file')
    if checkpoint and keys.get(checkpoint['slot']) not in (None, checkpoint['old_hash']):
        state.pop('submitted', None)
        state.pop('retry_id', None)
        state.pop('awaiting_file')

    # Existing jobs can have gaps. Reuse valid later files instead of requesting them again.
    def next_slot():
        return state.get('retry_id') or next((i for i in slots if i not in keys), None)

    active = next_slot()
    if args.retry:
        if state.get('submitted'):
            raise ValueError('当前任务仍在处理，先查询已有任务的结果。')
        if active is not None and args.retry != active:
            raise ValueError(f'先完成第 {active} 张，再修正其他编号。')
        active = state['retry_id'] = args.retry
        state['awaiting_file'] = dict(slot=active, old_hash=keys.get(active))

    if args.submitted or args.failed:
        number, task_id = (args.submitted or args.failed)[0]
        if int(number) != active or not task_id.strip():
            raise ValueError('任务编号必须对应当前表情，且需要有效的宿主任务 ID。')
        if args.submitted:
            if state.get('submitted') not in (None, task_id):
                raise ValueError('这个编号已有运行中的任务，请先查询进度，不要重复提交。')
            state['submitted'] = task_id
            state['awaiting_file'] = dict(slot=active, old_hash=keys.get(active))
        else:
            if state.get('submitted') != task_id:
                raise ValueError('任务 ID 与当前记录不符，不能解除等待。')
            state.pop('submitted')

    errors = {}
    if args.add:
        number, file = args.add[0]
        i = int(number)
        if i not in slots:
            raise ValueError('表情编号应为 1 至 6。')
        path = Path(file)
        if i != active:
            # A repeated delivery of an accepted photo cannot advance another step.
            if i not in keys or digest(path) != keys[i]:
                if active is None:
                    raise ValueError(f'六张已完成。更正已有照片请先用 --retry {i}。')
                raise ValueError(f'请先完成第 {active} 张。当前不能接收第 {i} 张。')
        else:
            try:
                key = digest(path)
                if key in keys.values():
                    raise ValueError('文件与原照或已收照片重复，请确认本次成图。')
                iw, ih = read(path).size
                w, h = state['size']
                if abs(iw*h/(ih*w)-1) > .03:
                    raise ValueError('与原照比例不符，请取同构图单张照片。')
                save_copy(path, slots[i])
                keys[i] = key
                state.pop('submitted', None)
                state.pop('retry_id', None)
                state.pop('awaiting_file', None)
                active = next_slot()
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                errors[i] = str(exc)
    write_json(state_path, state)
    track = work/'track.media'
    if args.audio:
        save_copy(args.audio, track)
    audio = track if track.exists() else None
    if active is not None:
        task_id = state.get('submitted')
        if errors:
            action = f'第 {active} 张未验收，先处理 errors，检查已有结果，禁止推进或重复发起。'
        elif task_id:
            action = f'只查询第 {active} 张的任务。拿到成图并验收后用 --add {active} 图片路径保存。'
        else:
            action = (f'只用图1生成第 {active} 张。等待完成并验收，使用同一 --job 和 --add {active} 图片路径保存。'
                      '保存成功后按新的返回值继续。')
        return dict(status='waiting_image' if task_id else 'needs_images',
                    model_preference='Seedream 5.0 Pro', style='original', kind=state['kind'],
                    reference_path=str(source), active_id=active, task_id=task_id,
                    completed=[i for i in slots if i in keys and i != active],
                    batch_size=0 if task_id else 1,
                    pending=[] if task_id else [request(active, state['subject'], state['kind'])],
                    errors=errors, next_action=action, publish_file_paths=[])

    inputs = [source, *slots.values()]
    fingerprint = [keys[i] for i in range(7)] + [digest(audio) if audio else None, state['face']]
    if not (receipt.is_file() and out.is_file()
            and json.loads(receipt.read_text(encoding='utf-8')) == fingerprint):
        encode(inputs, state['face'], audio, out)
        write_json(receipt, fingerprint)
    return dict(status='success', kind=state['kind'], style='original', size=[W, H], fps=FPS, frames=FRAMES, seconds=FRAMES/FPS,
                cut_frames=CUTS, audio=bool(audio), publish_file_paths=[str(out)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True, type=Path, help='本次独立工作目录，可续接')
    parser.add_argument('--source', type=Path, help='首次运行提供原图')
    parser.add_argument('--face', help='原图正向显示时脸框的归一化 cx,cy,w,h')
    parser.add_argument('--kind', choices=KINDS, help='人物 person，猫 cat，狗 dog，其他宠物 pet')
    parser.add_argument('--subject', '--person', help='主角的位置、物种和辨识特征')
    parser.add_argument('--style', choices=('original',), help=argparse.SUPPRESS)
    parser.add_argument('--audio', type=Path, help='可选，本次用户指定的本地音频或含声视频')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--retry', type=int, choices=range(1, 7), help='仅取指定编号的重做指令，保留已有照片和成片')
    mode.add_argument('--add', action='append', nargs=2, metavar=('ID', 'FILE'), help='仅接收当前编号的成图')
    mode.add_argument('--submitted', action='append', nargs=2, metavar=('ID', 'TASK'), help='登记当前异步任务，等待成图')
    mode.add_argument('--failed', action='append', nargs=2, metavar=('ID', 'TASK'), help='确认任务终止后解除等待，仍停在本张')
    args = parser.parse_args()
    try:
        if len(args.add or args.submitted or args.failed or []) > 1:
            raise ValueError('每次只处理当前一张。请等本张完成后再继续。')
        print(json.dumps(run(args), ensure_ascii=False))
    except (OSError, ImportError, ValueError, RuntimeError, Image.DecompressionBombError) as err:
        print(json.dumps(dict(status='failed', error=str(err), publish_file_paths=[]), ensure_ascii=False))
        raise SystemExit(1)
