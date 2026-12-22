import { useState, type AnchorHTMLAttributes } from "react";
import { useTranslation } from "react-i18next";
import { buildAuthHeaders } from "../../api/authHeaders";
import { chatApi } from "../../api/modules/chat";
import { useAppMessage } from "../../hooks/useAppMessage";
import { DownloadCancelledError, downloadFileFromUrl } from "../../utils/downloadFileFromUrl";
import { parseChatFileLink } from "./internalFileLinks";
import { CHAT_FILE_FRAGMENT } from "./normalizeChatFileLinks";

/** Download generated files without navigating away from the conversation. */
export function ChatFileLink({
  href = "", children, title,
}: AnchorHTMLAttributes<HTMLAnchorElement>) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [downloading, setDownloading] = useState(false);
  let destination = href;
  if (href.startsWith(CHAT_FILE_FRAGMENT)) {
    try {
      const decoded = decodeURIComponent(href.slice(CHAT_FILE_FRAGMENT.length));
      destination = decoded.startsWith("file:///") ? decoded : "";
    } catch {
      destination = "";
    }
  }
  const target = parseChatFileLink(destination, chatApi.filePreviewUrl);
  if (!target?.artifactUrl) {
    return <a href={href} title={title} target="_blank" rel="noopener noreferrer">{children}</a>;
  }
  const download = async () => {
    if (downloading) return;
    setDownloading(true);
    try {
      await downloadFileFromUrl(target.artifactUrl!, target.path.split("/").pop()!, {
        headers: buildAuthHeaders(), errorMessage: t("files.downloadFailed"),
      });
    } catch (error) {
      if (!(error instanceof DownloadCancelledError)) message.error(t("files.downloadFailed"));
    } finally {
      setDownloading(false);
    }
  };
  return (
    <button
      type="button" title={title} disabled={downloading}
      style={{ background: "none", border: 0, padding: 0, font: "inherit", color: "var(--ant-color-link, #1677ff)", textDecoration: "underline", cursor: downloading ? "wait" : "pointer" }}
      onClick={(event) => { event.stopPropagation(); void download(); }}
    >
      {children}
    </button>
  );
}
