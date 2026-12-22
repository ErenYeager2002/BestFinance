# -*- coding: utf-8 -*-
# flake8: noqa: E501
# pylint: disable=line-too-long,too-many-return-statements
import os
import mimetypes
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree
from urllib.parse import unquote

from agentscope.tool import ToolChunk
from agentscope.message import ToolResultState
from agentscope.message import TextBlock, DataBlock, URLSource

from ...runtime.tool_registry import tool_descriptor
from .file_io import _resolve_file_path, _path_to_file_url


@tool_descriptor(
    requires_sandbox=("file_read",),
    async_execution=True,
    tool_type="file",
    target_param="file_path",
    policy_name="SendFileToUser",
    default_policy="allow",
    policy_reason="File send to user (global)",
    ui_description="Send files to user",
    ui_icon="📤",
)
async def send_file_to_user(
    file_path: str,
) -> ToolChunk:
    """Send a file to the user.

    Args:
        file_path (`str`):
            Path to the file to send.

    Returns:
        `ToolChunk`:
            The tool response containing the file or an error message.
    """

    # Decode percent-encoded chars (model may pass URL-encoded paths from context)
    # then normalize Unicode (macOS NFD vs NFC).
    file_path = unquote(file_path)
    file_path = os.path.expanduser(unicodedata.normalize("NFC", file_path))

    # Join a relative path onto the primary project dir. NOT a containment
    # check — access is gated by the governance rules and the guard chain
    # (see ``_resolve_file_path``). The guard is only for malformed input
    # that ``Path`` itself rejects (e.g. an embedded NUL byte).
    try:
        file_path = _resolve_file_path(file_path)
    except ValueError as e:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[TextBlock(text=f"Error: {e}")],
        )

    if not os.path.exists(file_path):
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    text=f"Error: The file {file_path} does not exist.",
                ),
            ],
        )

    if not os.path.isfile(file_path):
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    text=f"Error: The path {file_path} is not a file.",
                ),
            ],
        )

    # Hub attachments are downloaded through the preview endpoint. Reuse its
    # access policy before emitting a link that the endpoint would reject.
    if os.environ.get("QWENPAW_HUB_RUNTIME_ID"):
        from ...app.routers.files import _check_path

        if _check_path(Path(file_path)):
            return ToolChunk(
                is_last=True,
                state=ToolResultState.ERROR,
                content=[TextBlock(text="文件未交付：当前下载权限不允许访问此文件。")],
            )

    # Hub console publishes a verified snapshot. Other channels need the local path.
    from ...app.agent_context import get_current_channel
    from ...services.artifact_validation import validate_artifact

    try:
        path = Path(file_path)
        if os.environ.get("QWENPAW_HUB_RUNTIME_ID") and get_current_channel() == "console":
            from ...services.delivered_files import publish_delivery
            file_url = await publish_delivery(path)
        else:
            validate_artifact(path, path.name)
            file_url = _path_to_file_url(file_path)
    except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[TextBlock(text=(f"文件未交付：{exc}。" if type(exc) is ValueError else f"文件未交付：结构检查失败（{type(exc).__name__}）。请检查实际文件内容后再交付。"))],
        )

    # Detect MIME type
    mime_type, _ = mimetypes.guess_type(file_path)
    if mime_type is None:
        # Default to application/octet-stream for unknown types
        mime_type = "application/octet-stream"

    try:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.SUCCESS,
            content=[
                DataBlock(
                    source=URLSource(
                        url=file_url,
                        media_type=mime_type,
                    ),
                    name=os.path.basename(file_path),
                ),
                TextBlock(text="File validated and prepared for download. This does not verify business calculations."),
            ],
        )

    except Exception as e:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    text=f"Error: Send file failed due to \n{e}",
                ),
            ],
        )
