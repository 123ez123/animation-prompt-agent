import { Dropdown, Tooltip } from "antd";
import {
  AimOutlined,
  ArrowDownOutlined,
  ArrowUpOutlined,
  BgColorsOutlined,
  DeleteOutlined,
  PlusOutlined,
  ToolOutlined,
  UserSwitchOutlined,
} from "@ant-design/icons";
import {
  IMAGE_NODE_TOOL_DEFINITIONS,
  IMAGE_NODE_TOOL_STRENGTH_LABELS,
  createImageNodeTool,
  getImageNodeToolDefinition,
  normalizeImageNodeTools,
  type ImageNodeToolConfig,
  type ImageNodeToolStrength,
  type ImageNodeToolType,
} from "../../utils/imageNodeTools";

interface ImageNodeToolPanelProps {
  value: unknown;
  hasReferences: boolean;
  onChange: (tools: ImageNodeToolConfig[]) => void;
}

function ToolIcon({ type }: { type: ImageNodeToolType }) {
  if (type === "character_consistency") return <UserSwitchOutlined />;
  if (type === "composition_lock") return <AimOutlined />;
  return <BgColorsOutlined />;
}

export default function ImageNodeToolPanel({ value, hasReferences, onChange }: ImageNodeToolPanelProps) {
  const tools = normalizeImageNodeTools(value);
  const available = IMAGE_NODE_TOOL_DEFINITIONS.filter((definition) => !tools.some((tool) => tool.type === definition.type));
  const activeCount = tools.filter((tool) => tool.enabled).length;

  const updateTool = (id: string, patch: Partial<ImageNodeToolConfig>) => {
    onChange(tools.map((tool) => tool.id === id ? { ...tool, ...patch } : tool));
  };

  const moveTool = (index: number, direction: -1 | 1) => {
    const nextIndex = index + direction;
    if (nextIndex < 0 || nextIndex >= tools.length) return;
    const next = [...tools];
    [next[index], next[nextIndex]] = [next[nextIndex], next[index]];
    onChange(next);
  };

  return (
    <section className="image-node-tools" aria-label="图片节点工具" data-testid="image-node-tool-panel">
      <header className="image-node-tools-header">
        <div><ToolOutlined /><span>节点工具</span><b>{activeCount}</b></div>
        <Dropdown
          trigger={["click"]}
          placement="bottomRight"
          disabled={!available.length}
          menu={{
            items: available.map((definition) => ({
              key: definition.type,
              label: (
                <span className="image-node-tool-menu-item">
                  <ToolIcon type={definition.type} />
                  <span><b>{definition.label}</b><small>{definition.description}</small></span>
                </span>
              ),
            })),
            onClick: ({ key }) => onChange([...tools, createImageNodeTool(key as ImageNodeToolType)]),
          }}
        >
          <button type="button" className="image-node-tool-add" aria-label="添加图片节点工具" disabled={!available.length}>
            <PlusOutlined /> 添加
          </button>
        </Dropdown>
      </header>

      {!tools.length ? (
        <button type="button" className="image-node-tools-empty" onClick={() => onChange([createImageNodeTool("cinematic_finish")])}>
          <ToolOutlined /><span><b>添加生成前处理</b><small>角色、构图与画面质感</small></span><PlusOutlined />
        </button>
      ) : (
        <div className="image-node-tool-list">
          {tools.map((tool, index) => {
            const definition = getImageNodeToolDefinition(tool.type);
            const waitingReference = tool.enabled && definition.requiresReference && !hasReferences;
            return (
              <article key={tool.id} className={`image-node-tool${tool.enabled ? " is-enabled" : " is-disabled"}${waitingReference ? " is-waiting" : ""}`}>
                <div className="image-node-tool-index">{String(index + 1).padStart(2, "0")}</div>
                <div className="image-node-tool-icon"><ToolIcon type={tool.type} /></div>
                <div className="image-node-tool-copy">
                  <strong>{definition.label}</strong>
                  <small>{waitingReference ? "等待参考图" : tool.enabled ? definition.shortLabel + "处理" : "已暂停"}</small>
                </div>
                <select
                  aria-label={`${definition.label}强度`}
                  value={tool.strength}
                  disabled={!tool.enabled}
                  onChange={(event) => updateTool(tool.id, { strength: event.target.value as ImageNodeToolStrength })}
                >
                  {Object.entries(IMAGE_NODE_TOOL_STRENGTH_LABELS).map(([strength, label]) => <option key={strength} value={strength}>{label}</option>)}
                </select>
                <Tooltip title={tool.enabled ? "暂停工具" : "启用工具"}>
                  <button
                    type="button"
                    className="image-node-tool-switch"
                    role="switch"
                    aria-checked={tool.enabled}
                    aria-label={`${tool.enabled ? "停用" : "启用"}${definition.label}`}
                    onClick={() => updateTool(tool.id, { enabled: !tool.enabled })}
                  ><i /></button>
                </Tooltip>
                <div className="image-node-tool-actions">
                  <Tooltip title="上移"><button type="button" aria-label={`上移${definition.label}`} disabled={index === 0} onClick={() => moveTool(index, -1)}><ArrowUpOutlined /></button></Tooltip>
                  <Tooltip title="下移"><button type="button" aria-label={`下移${definition.label}`} disabled={index === tools.length - 1} onClick={() => moveTool(index, 1)}><ArrowDownOutlined /></button></Tooltip>
                  <Tooltip title="移除"><button type="button" aria-label={`移除${definition.label}`} onClick={() => onChange(tools.filter((item) => item.id !== tool.id))}><DeleteOutlined /></button></Tooltip>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {tools.length > 0 && (
        <footer className="image-node-tools-footer">
          <span>{activeCount ? `生成时按 01 → ${String(tools.length).padStart(2, "0")} 执行` : "当前没有启用的工具"}</span>
          <small>合并到本次提示词</small>
        </footer>
      )}
    </section>
  );
}
