# Local workflows preview for Windows

Optional single-owner stdio MCP server. Install separately from the CLI bridge. The existing CLI, login startup and tunnel configuration are unchanged. Only connect a trusted private client. Do not publish this server as an unauthenticated HTTP endpoint.

## Setup

1. Copy this directory outside the checkout into a private Windows folder accessible only to the operator. Keep it outside all projects granted to automation. Use Python 3.12 and install mcp==1.29.0 in the server environment.
2. Run `python test_queue.py` for an isolated smoke test. Review scripts before enabling tools. In PowerShell run the following with your own executable paths.

```powershell
python configure.py --home $ModelHome --python $MotionPython --blender $Blender --ffmpeg $FFmpeg
python local.py grant animation animation
python -I -X utf8 server.py
```

Use the last command as a stdio transport, with an absolute path to server.py. The first command records local program paths and SHA-256 pins. Reconfigure after reviewing changes. No grant is enabled automatically. To disable future requests use `python local.py revoke animation`. Never grant a workspace containing the server, model cache, executable environment or output root. A trusted operator controls installation and recovery. Use `python local.py drain` after an interrupted worker exits. Inspect uncertain jobs before taking further action.

## Workflow

- Call tinyops_local_health to inspect available grants and get a request_id.
- Call tinyops_local_submit with that ID, project animation, your source label and scene forge, carry or free. For free, supply an English description in the description field. Seed defaults to 27. Reuse an ID only for an identical request.
- Call tinyops_local_task with task_id and action status. A queued job is pending. Only completed has an output manifest. Use cancel for cancellation. Use verify to recompute the archive digest. Use get with byte offsets for clients without direct local file access. Prefer the validated MP4 copies under Downloads/TinyOps-Animation/TASK_ID on a trusted remote desktop client. Check the final size and SHA-256.
- For an isolated UTF-8 processing demo run `python local.py grant sample python`. Submit project sample with upload true, call tinyops_local_put with consecutive base64 blocks up to 24576 decoded bytes and the full SHA-256, then tinyops_local_task with action commit. Files and SQLite history remain local. Never commit the running directory.
- Optional Codex development requires a separately installed CLI, --codex in configure.py and an explicit local `python local.py grant dev codex PATH` confirmation. Review the writable workspace and sandbox. Do not point it at untrusted projects. Reports require separate local review. This preview does not provide multi-tenant isolation.

## Animation dependencies and limits

Provide your own licensed offline Kimodo-SOMA-RP-v1.2 checkpoints at the Kimodo checkpoint root, Hugging Face cache under its hub subdirectory, Meta-Llama-3-8B-Instruct at the revision in animation/llama-manifest.json, and McGill LLM2Vec MNTP and supervised adapters. Use a trusted local cache with one reviewed adapter snapshot per adapter. Weights, tokens, downloaded assets and generated outputs are excluded. Respect each upstream license.

Motion Python needs Kimodo, GPU PyTorch with CUDA and BF16, Transformers, Accelerate, safetensors, NumPy, SciPy and Pillow. Blender 5.2 with NVIDIA OptiX, FFmpeg with libx264, ffprobe next to FFmpeg, and the Windows Bahnschrift font are required. The example renders a generic mannequin. The raw clip and BVH/NPZ precede contact adjustments. Forge uses wrist extrema, reach adjustment and a rigid hammer. Carry uses grip and foot corrections. This is a fixed 324-frame, 30 fps review workflow. New objects and interactions need new reviewed scene adapters. No general physics guarantee.

Run only one worker per installation. Check disk and GPU capacity before large batches. Review logs locally. Retain task state and clean intermediate frames under runs manually after verifying results. A repeated request never intentionally reruns a completed task.

