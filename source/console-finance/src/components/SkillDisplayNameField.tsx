import { useState } from "react";
import { Button, Form, Input } from "@agentscope-ai/design";
import api from "../api";
import { useAppMessage } from "../hooks/useAppMessage";

export function SkillDisplayNameField({ skillName, onTranslated }: {
  skillName?: string;
  onTranslated: (value: string) => void;
}) {
  const [pending, setPending] = useState(false);
  const { message } = useAppMessage();
  const translate = async () => {
    if (!skillName) return;
    setPending(true);
    try {
      const result = await api.translateSkillDisplayName(skillName);
      if (result.translated) {
        onTranslated(result.display_name);
        message.success("已获取中文名称；已手动设置的名称会保留");
      } else message.warning("暂未取得中文名，可手动填写或稍后重试");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "翻译失败，请重试");
    } finally { setPending(false); }
  };
  return <>
    <Form.Item name="display_name" label="中文名称"
      extra="只修改显示名称，英文标识与技能调用保持不变"
      rules={[{pattern: /[\u3400-\u9fff]/, message: "名称需包含中文"}, {max: 32, message: "最多32个字"}]}>
      <Input maxLength={32} placeholder="导入后自动生成，也可手动修改" />
    </Form.Item>
    {skillName && <Button size="small" loading={pending} onClick={() => void translate()} style={{marginBottom: 16}}>获取／重试中文名</Button>}
  </>;
}
