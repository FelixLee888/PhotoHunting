#!/usr/bin/env python3
"""One local image-edit trial. Separate process/environment; no originals overwritten."""
import argparse
import json
import os
from pathlib import Path
import platform
import sys
import time
from importlib.metadata import version

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'data/image-edit/models/qwen-image-edit-2511-q4'

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=('qwen','flux','qwen21'), default='qwen')
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--prompt', required=True)
    parser.add_argument('--mask', type=Path)
    parser.add_argument('--steps', type=int, default=20)
    parser.add_argument('--width', type=int, default=512)
    parser.add_argument('--height', type=int, default=288)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--memory-gb', type=float, default=32)
    args = parser.parse_args()
    configurations = {
        'qwen': ('qwen-image-edit-2511-q4','mflux-community/qwen-image-edit-2511-mflux-q4','3c74aab7dd79e6a8148c329cbca78c00c049ec3b','qwen-image-edit-2511','mflux-generate-qwen-edit'),
        'flux': ('flux2-klein-9b-q4','mflux-community/flux2-klein-9b-mflux-q4','fcbc7528d6b4193cca919390a2a8b5b59e601f65','flux2-klein-9b','mflux-generate-flux2-edit'),
        'qwen21': ('qwen-image-2-1-q4','mflux-community/qwen-image-2-1-mflux-q4','b6c0fc76350650482d13aea89b316c28cd487f7f','qwen-image-2.1','mflux-generate-qwen-2.1-edit'),
    }
    directory, repo, revision, base_model, command = configurations[args.engine]
    model_path = ROOT / 'data/image-edit/models' / directory
    if args.mask and (args.engine != 'qwen21' or not args.mask.is_file()): parser.error('Masks require qwen21 and an existing mask file.')
    if args.engine == 'qwen21' and (args.width % 32 or args.height % 32): parser.error('Qwen2.1 dimensions must be multiples of32.')
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        parser.error('This runtime requires an Apple Silicon Mac.')
    if not args.input.is_file(): parser.error('Input does not exist.')
    if args.output.exists() or args.output.resolve() == args.input.resolve(): parser.error('Choose a new output path; existing files are never overwritten.')
    if not 1 <= args.steps <= 50: parser.error('Steps must be between 1 and 50.')
    if any(n < 128 or n > 1536 or n % 16 for n in (args.width,args.height)): parser.error('Dimensions must be multiples of16 between128 and1536.')
    if not 8 <= args.memory_gb <= 32: parser.error('MLX memory limit must be between8 and32GiB.')
    for component in ('transformer','text_encoder','vae'):
        index = model_path / component / 'model.safetensors.index.json'
        if not index.is_file(): parser.error(f'Model download is not complete: {component} index missing.')
        paths = set(json.loads(index.read_text()).get('weight_map',{}).values())
        if not paths or any(not (index.parent / name).is_file() for name in paths): parser.error(f'Model download is not complete: {component} weights missing.')
    for key,value in {'HF_HUB_OFFLINE':'1','HF_HUB_DISABLE_TELEMETRY':'1','DO_NOT_TRACK':'1','TOKENIZERS_PARALLELISM':'false','HF_HUB_DISABLE_UPDATE_CHECK':'1'}.items(): os.environ[key]=value
    import mlx.core as mx
    mx.set_memory_limit(int(args.memory_gb * 1024**3))
    mx.set_cache_limit(512 * 1024**2)
    if args.engine == 'qwen':
        from mflux.models.qwen.cli.qwen_image_edit_generate import main as generate
    elif args.engine == 'flux':
        from mflux.models.flux2.cli.flux2_edit_generate import main as generate
    else:
        from mflux.models.qwen21.cli.qwen21_edit_generate import main as generate
    args.output.parent.mkdir(parents=True,exist_ok=True)
    started=time.monotonic()
    record={'model':repo,'revision':revision,'input':str(args.input),'output':str(args.output),'prompt':args.prompt,'steps':args.steps,'width':args.width,'height':args.height,'seed':args.seed,'memory_limit_gib':args.memory_gb,'mflux':version('mflux'),'mlx':version('mlx'),'status':'running','mask':str(args.mask) if args.mask else None}
    sys.argv=[command,'--model',str(model_path),'--base-model',base_model,'--image-paths',str(args.input),'--output',str(args.output),'--prompt',args.prompt,'--width',str(args.width),'--height',str(args.height),'--steps',str(args.steps),'--seed',str(args.seed),'--guidance','2.5' if args.engine == 'qwen' else '1.0','--low-ram','--mlx-cache-limit-gb','0.5','--no-exif']
    if args.engine == 'qwen21': sys.argv += ['--output-resolution','512']
    if args.mask: sys.argv += ['--mask-image',str(args.mask)]
    try:
        generate()
        if not args.output.is_file(): raise RuntimeError('Generation ended without an output image.')
        record['status']='completed'
    except BaseException as error:
        record['status']='failed';record['error']=str(error)
        raise
    finally:
        record['elapsed_seconds']=round(time.monotonic()-started,2)
        record['peak_mlx_gib']=round(mx.get_peak_memory()/1024**3,2)
        args.output.with_suffix('.run.json').write_text(json.dumps(record,indent=2))
        print(json.dumps({key:record[key] for key in ('status','elapsed_seconds','peak_mlx_gib')}),flush=True)

if __name__ == '__main__': main()
