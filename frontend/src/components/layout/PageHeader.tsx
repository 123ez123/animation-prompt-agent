import type { ReactNode } from "react";
import { Typography, Breadcrumb } from "antd";
import { useNavigate } from "react-router-dom";

export interface PageHeaderProps {
  /** The leading icon (rendered in accent color) */
  icon?: ReactNode;
  /** Main page title */
  title: string;
  /** Secondary description line */
  subtitle?: string;
  /** Optional breadcrumb segments */
  breadcrumb?: { label: string; path?: string }[];
  /** Actions rendered on the right (buttons, etc.) */
  extra?: ReactNode;
}

/**
 * Unified page header component.
 *
 * Replaces the repetitive inline `display:flex; justifyContent:space-between`
 * pattern used across every page. Provides consistent spacing, typography,
 * breadcrumb support, and a lively accent-icon treatment.
 */
export default function PageHeader({ icon, title, subtitle, breadcrumb, extra }: PageHeaderProps) {
  const navigate = useNavigate();

  return (
    <div className="page-header">
      <div className="page-header-left">
        {/* Breadcrumb */}
        {breadcrumb && breadcrumb.length > 0 && (
          <Breadcrumb
            items={breadcrumb.map((seg) => ({
              title: seg.path ? (
                <a
                  href={seg.path}
                  onClick={(e) => {
                    e.preventDefault();
                    if (seg.path) navigate(seg.path);
                  }}
                  style={{ color: "var(--text-secondary)" }}
                >
                  {seg.label}
                </a>
              ) : (
                <span style={{ color: "var(--text-muted)" }}>{seg.label}</span>
              ),
            }))}
            style={{ marginBottom: 4 }}
          />
        )}

        {/* Title with icon */}
        <div className="page-header-title">
          {icon}
          <Typography.Title level={1}>{title}</Typography.Title>
        </div>

        {/* Subtitle */}
        {subtitle && <div className="page-header-subtitle">{subtitle}</div>}
      </div>

      {/* Actions */}
      {extra && <div className="page-header-actions">{extra}</div>}
    </div>
  );
}
