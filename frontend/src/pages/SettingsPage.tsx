import { useNavigate, useSearchParams } from "react-router-dom";
import SettingsModal from "../components/layout/SettingsModal";

export default function SettingsPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const initialTab = searchParams.get("tab") || "basic";

  return (
    <SettingsModal
      open
      pageMode
      initialTab={initialTab}
      onClose={() => navigate(-1)}
    />
  );
}
