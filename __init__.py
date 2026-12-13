from .nodes import HordeWorkerBrowser, HordeModelBrowser, HordeImageGenerator

NODE_CLASS_MAPPINGS = {
    'HordeWorkerBrowser': HordeWorkerBrowser,
    'HordeModelBrowser': HordeModelBrowser,
    'HordeImageGenerator': HordeImageGenerator,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    'HordeWorkerBrowser': 'Horde Worker Browser',
    'HordeModelBrowser': 'Horde Model Browser',
    'HordeImageGenerator': 'Horde Image Generator',
}
__all__ = ['NODE_CLASS_MAPPINGS', 'NODE_DISPLAY_NAME_MAPPINGS']
