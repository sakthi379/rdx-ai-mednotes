"""Resolve and validate the requested PyTorch inference device."""


def resolve_device(requested, torch):
    mps = getattr(torch.backends, 'mps', None)
    mps_available = bool(mps and mps.is_available())
    cuda_available = bool(torch.cuda.is_available())
    if requested == 'auto':
        return 'cuda' if cuda_available else 'mps' if mps_available else 'cpu'
    if requested == 'mps' and not mps_available:
        raise RuntimeError('Apple GPU (MPS) is unavailable. Try --device cpu or --device auto.')
    if requested == 'cuda' and not cuda_available:
        raise RuntimeError('NVIDIA CUDA is unavailable. Check the NVIDIA driver and install a CUDA-enabled PyTorch build, or use --device cpu.')
    return requested
