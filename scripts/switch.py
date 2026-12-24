"""Plan independent portrait edits and assemble a 12.2 second emoji relay."""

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
    ('露齿大笑', '眼尾弯起，脸颊自然上提，嘴角向两边扬起，开口笑出一排符合年龄的牙齿。'),
    ('气鼓鼓', '两侧眉头向鼻梁下压，眉心蹙起，直视镜头，闭紧嘴唇，嘴角明显下撇。保持原肤色。'),
    ('翻白眼', '头不动，两眼同时往上方看，虹膜上缘被上眼睑遮住，下方露眼白。瞳孔清楚、有焦点，嘴唇抿平。'),
    ('吃惊', '双眉抬高，双眼睁圆看镜头，下巴自然下落，嘴巴张成清晰的竖向 O 形。双手保持原处。'),
    ('眨眼吐舌', '画面左边的眼睛笑着闭紧，另一眼睁开，嘴角扬起，自然伸出一小截粉色舌头，俏皮做鬼脸。'),
    ('委屈含泪', '眉头向内上方抬起，双眼湿润有泪光，下眼睑蓄着薄薄的泪水，嘴角下垂，下唇轻轻前噘，快要哭了。'),
)


def request(n, person):
    name, action = EDIT[n-1]
    prompt = (
        f'以这张原照作局部表情编辑，只改变{person}的面部表情。{action}'
        '表情鲜明，符合原照的年龄、五官比例和真实肌肉运动。保留本人身份、脸型、皮肤纹理、'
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
        state = dict(size=read(args.source).size, face=face, person=args.person or '画面中的主要人物')
        save_copy(args.source, source)
        state['source_hash'] = digest(source)
        write_json(state_path, state)
    state = json.loads(state_path.read_text(encoding='utf-8'))
    if (digest(source) != state['source_hash'] or (args.source and digest(args.source) != state['source_hash'])
            or (face and face != state['face']) or (args.person and args.person != state['person'])):
        raise ValueError('原照、主角或脸框发生变化，请用新 --job，避免串图。')

    slots = {i: work/f'look-{i}.img' for i in range(1, 7)}
    incoming = list(enumerate(args.looks, 1)) if args.looks else args.add or []
    ids = [int(i) for i, _ in incoming]
    if len(ids) != len(set(ids)) or any(i not in slots for i in ids):
        raise ValueError('--add 需用 1 到 6 的编号，同一次提交不能重复。')
    keys = {0: state['source_hash']}
    keys.update({i: digest(path) for i, path in slots.items() if path.is_file()})
    errors = {}
    for i, (_, file) in zip(ids, incoming):
        try:
            path = Path(file)
            key = digest(path)
            if keys.get(i) == key:
                continue
            if key in keys.values():
                raise ValueError('与原照或其他编号文件相同，请检查素材。')
            iw, ih = read(path).size
            w, h = state['size']
            if abs(iw*h/(ih*w)-1) > .03:
                raise ValueError('与原照比例不符，请取同构图单张照片。')
            save_copy(path, slots[i])
            keys[i] = key
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            errors[i] = str(exc)
    track = work/'track.media'
    if args.audio:
        save_copy(args.audio, track)
    audio = track if track.exists() else None
    pending = [request(i, state['person']) for i in slots if i not in keys or i in errors]
    if pending:
        return dict(status='needs_images', model_preference='Seedream 5.0 Pro',
                    pending=pending, errors=errors, publish_file_paths=[])

    inputs = [source, *slots.values()]
    fingerprint = [keys[i] for i in range(7)] + [digest(audio) if audio else None]
    if not (receipt.is_file() and out.is_file()
            and json.loads(receipt.read_text(encoding='utf-8')) == fingerprint):
        encode(inputs, state['face'], audio, out)
        write_json(receipt, fingerprint)
    return dict(status='success', size=[W, H], fps=FPS, frames=FRAMES, seconds=FRAMES/FPS,
                cut_frames=CUTS, audio=bool(audio), publish_file_paths=[str(out)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True, type=Path, help='本次独立工作目录，可续接')
    parser.add_argument('--source', type=Path, help='首次运行提供原图')
    parser.add_argument('--face', help='原图正向显示时脸框的归一化 cx,cy,w,h')
    parser.add_argument('--person', help='需要编辑的人物位置及辨识特征')
    parser.add_argument('--audio', type=Path, help='可选，本次用户指定的本地音频或含声视频')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--add', action='append', nargs=2, metavar=('ID', 'FILE'))
    mode.add_argument('--looks', type=Path, nargs=6, help='按编号顺序传入六张表情照')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), ensure_ascii=False))
    except (OSError, ImportError, ValueError, RuntimeError, Image.DecompressionBombError) as err:
        print(json.dumps(dict(status='failed', error=str(err), publish_file_paths=[]), ensure_ascii=False))
        raise SystemExit(1)
