import { useState } from "react";
import { useTranslation } from "react-i18next";
import { App, Button, Input, Modal } from "antd";
import { Trash2 } from "lucide-react";
import type { HubUser } from "../../api/modules/hub";

type Props = {
  user: HubUser;
  me: HubUser;
  disabled?: boolean;
  onDelete: (user: HubUser, username: string) => Promise<void>;
};

export default function DeleteUserButton({
  user,
  me,
  disabled,
  onDelete,
}: Props) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [username, setUsername] = useState("");
  const [busy, setBusy] = useState(false);
  const self = user.user_id === me.user_id;
  const inputId = `delete-user-username-${user.user_id}`;
  const confirm = async () => {
    if (self || busy || username !== user.username) return;
    setBusy(true);
    try {
      await onDelete(user, username);
      message.success(t("hub.userDeletion.success"));
      setOpen(false);
      setUsername("");
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : t("hub.errors.actionFailed"),
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Button
        danger
        size="small"
        icon={<Trash2 size={14} />}
        disabled={self || disabled}
        title={self ? t("hub.userDeletion.self") : undefined}
        onClick={() => {
          setUsername("");
          setOpen(true);
        }}
      >
        {t("hub.userDeletion.delete")}
      </Button>
      <Modal
        open={open}
        title={t("hub.userDeletion.title", {
          username: user.username,
        })}
        okText={t("hub.userDeletion.confirm")}
        cancelText={t("common.cancel")}
        okButtonProps={{
          danger: true,
          "aria-label": t("hub.userDeletion.confirm"),
          disabled: self || username !== user.username,
        }}
        confirmLoading={busy}
        closable={!busy}
        maskClosable={!busy}
        keyboard={!busy}
        cancelButtonProps={{ disabled: busy }}
        onCancel={() => {
          if (!busy) setOpen(false);
        }}
        onOk={() => void confirm()}
      >
        <p>{t("hub.userDeletion.hint")}</p>
        <label htmlFor={inputId}>
          {t("hub.userDeletion.inputLabel", {
            username: user.username,
          })}
        </label>
        <Input
          id={inputId}
          value={username}
          disabled={busy}
          autoComplete="off"
          onChange={(event) => setUsername(event.target.value)}
          onPressEnter={() => void confirm()}
        />
      </Modal>
    </>
  );
}
