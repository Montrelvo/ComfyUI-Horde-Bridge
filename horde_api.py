import os
import requests

BASE_URL = 'https://aihorde.net/api/v2'


def request(method, endpoint, **kwargs):
    headers = {'apikey': os.environ.get('AI_HORDE_API_KEY', '0000000000'),
               'Client-Agent': 'ComfyUI-Horde-Bridge:0.1',
               'Content-Type': 'application/json'}
    response = requests.request(method, BASE_URL + endpoint, headers=headers,
                                timeout=30, **kwargs)
    response.raise_for_status()
    return response.json()


def get_workers():
    return request('GET', '/workers', params={'type': 'image'})


def get_worker(worker_id):
    return request('GET', f'/workers/{worker_id}')


def get_models():
    return request('GET', '/status/models', params={'type': 'image'})


def submit_generation(payload):
    return request('POST', '/generate/async', json=payload)


def check_generation(job_id):
    return request('GET', f'/generate/check/{job_id}')


def get_result(job_id):
    return request('GET', f'/generate/status/{job_id}')


def cancel_generation(job_id):
    return request('DELETE', f'/generate/status/{job_id}')
