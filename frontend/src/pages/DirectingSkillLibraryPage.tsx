import { useNavigate } from "react-router-dom";
import { Button, Space } from "antd";
import { ArrowLeftOutlined } from "@ant-design/icons";
import PageHeader from "../components/layout/PageHeader";
import DirectingSkillManager from "../components/settings/DirectingSkillManager";

export default function DirectingSkillLibraryPage() {
  const navigate = useNavigate();

  return (
    <div className="page-enter workspace-page" style={{ maxWidth: 1080, margin: "0 auto" }}>
      <PageHeader
        title="导演 Skill"
        subtitle="独立于主 Seedance Skill，仅控制摄影、构图、表演与节奏"
        breadcrumb={[{ label: "返回", path: "/" }]}
        extra={<Space><Button icon={<ArrowLeftOutlined />} onClick={() => navigate(-1)}>返回</Button></Space>}
      />
      <DirectingSkillManager />
    </div>
  );
}
