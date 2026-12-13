import base64
import io
import json
import time
import uuid

import numpy as np
import requests
import torch
from PIL import Image
from . import horde_api


class HordeWorkerBrowser:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'model_filter': ('STRING', {'default': ''})}}

    RETURN_TYPES = ('STRING',)
    RETURN_NAMES = ('workers_json',)
    FUNCTION = 'discover'
    CATEGORY = 'AI Horde/Discovery'
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float('nan')

    def discover(self, model_filter):
        workers = horde_api.get_workers()
        if model_filter:
            workers = [w for w in workers if model_filter.lower() in
                       json.dumps(w.get('models', [])).lower()]
        value = json.dumps(workers, indent=2)
        print(value)
        return (value,)


class HordeModelBrowser:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {}}

    RETURN_TYPES = ('STRING',)
    RETURN_NAMES = ('models_json',)
    FUNCTION = 'discover'
    CATEGORY = 'AI Horde/Discovery'
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float('nan')

    def discover(self):
        value = json.dumps(horde_api.get_models(), indent=2)
        print(value)
        return (value,)


class HordeImageGenerator:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {
            'positive_prompt': ('STRING', {'multiline': True}),
            'negative_prompt': ('STRING', {'multiline': True}),
            'model': ('STRING', {'default': 'stable_diffusion'}),
            'worker_ids': ('STRING', {'default': ''}),
            'width': ('INT', {'default': 512, 'min': 64, 'max': 2048, 'step': 64}),
            'height': ('INT', {'default': 512, 'min': 64, 'max': 2048, 'step': 64}),
            'steps': ('INT', {'default': 20, 'min': 1, 'max': 100}),
            'seed': ('INT', {'default': 42, 'min': 0, 'max': 4294967295}),
            'cfg_scale': ('FLOAT', {'default': 7.0, 'min': 1.0, 'max': 20.0, 'step': 0.5}),
            'timeout_seconds': ('INT', {'default': 600, 'min': 30, 'max': 3600}),
        }}

    RETURN_TYPES = ('IMAGE', 'STRING')
    RETURN_NAMES = ('image', 'metadata')
    FUNCTION = 'generate'
    CATEGORY = 'AI Horde/Generation'

    def generate(self, positive_prompt, negative_prompt, model, worker_ids,
                 width, height, steps, seed, cfg_scale, timeout_seconds):
        if not model.strip():
            raise ValueError('Enter a model name from Horde Model Browser.')
        selected = [str(uuid.UUID(w.strip())) for w in worker_ids.split(',') if w.strip()]
        if worker_ids.strip() and not selected:
            raise ValueError('Invalid worker list; refusing public fallback.')
        payload = {
            'prompt': positive_prompt + '###' + negative_prompt,
            'models': [model.strip()],
            'params': {'width': width, 'height': height, 'steps': steps,
                       'seed': str(seed), 'cfg_scale': cfg_scale, 'n': 1},
            'nsfw': False, 'r2': True, 'shared': False, 'allow_downgrade': False,
        }
        if selected:
            payload['workers'] = selected
            payload['worker_blacklist'] = False
        job_id = horde_api.submit_generation(payload)['id']
        print(f'Horde job submitted: {job_id}')
        deadline = time.monotonic() + timeout_seconds
        try:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Horde generation timed out.')
                status = horde_api.check_generation(job_id)
                if status.get('faulted'):
                    raise RuntimeError('Horde generation failed.')
                if status.get('done'):
                    break
                print('Horde queue position:', status.get('queue_position'),
                      'Estimated wait:', status.get('wait_time'))
                time.sleep(5)
        except BaseException:
            try:
                horde_api.cancel_generation(job_id)
            except Exception as exc:
                print(f'Horde cancellation failed: {exc}')
            raise
        generations = horde_api.get_result(job_id).get('generations', [])
        if not generations:
            raise RuntimeError('Horde returned no images.')
        generation = generations[0]
        if selected and generation.get('worker_id') not in selected:
            raise RuntimeError('Unexpected worker returned result.')
        if generation.get('state') in ('faulted', 'censored'):
            raise RuntimeError('Horde did not return a usable generation.')
        image_data = generation['img']
        if image_data.startswith('https://'):
            response = requests.get(image_data, timeout=60)
            response.raise_for_status()
            raw_image = response.content
        else:
            raw_image = base64.b64decode(image_data, validate=True)
        with Image.open(io.BytesIO(raw_image)) as source:
            image = source.convert('RGB')
        tensor = torch.from_numpy(np.array(image, dtype=np.float32) / 255.0).unsqueeze(0)
        metadata = {k: v for k, v in generation.items() if k != 'img'}
        metadata['job_id'] = job_id
        return tensor, json.dumps(metadata, indent=2)
