/* Outline icons (1.5px stroke, 16px default) per DESIGN.md (CodeTrace v1.2 §2 & §6) */

import type { ReactNode } from "react";

interface IconProps {
  size?: 16 | 20;
}

function SvgBase({ size = 16, children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export function CheckIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M20 6 9 17l-5-5" />
    </SvgBase>
  );
}

export function ClockIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </SvgBase>
  );
}

export function AlertIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 8v5" />
      <path d="M12 16h.01" />
    </SvgBase>
  );
}

export function CodeIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="m16 18 6-6-6-6" />
      <path d="m8 6-6 6 6 6" />
    </SvgBase>
  );
}

export function DocIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6" />
      <path d="M8 13h8" />
      <path d="M8 17h5" />
    </SvgBase>
  );
}

export function CommitIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="12" cy="12" r="3" />
      <path d="M3 12h6" />
      <path d="M15 12h6" />
    </SvgBase>
  );
}

export function IssueIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="12" cy="12" r="9" />
      <circle cx="12" cy="12" r="1" />
    </SvgBase>
  );
}

export function FolderEmptyIcon({ size = 20 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
    </SvgBase>
  );
}

export function SunIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2" />
      <path d="M12 20v2" />
      <path d="m4.93 4.93 1.41 1.41" />
      <path d="m17.66 17.66 1.41 1.41" />
      <path d="M2 12h2" />
      <path d="M20 12h2" />
      <path d="m6.34 17.66-1.41 1.41" />
      <path d="m19.07 4.93-1.41 1.41" />
    </SvgBase>
  );
}

export function MoonIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
    </SvgBase>
  );
}

export function CopyIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <rect x="9" y="9" width="13" height="13" rx="2" />
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </SvgBase>
  );
}

export function DownloadIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <path d="M7 10l5 5 5-5" />
      <path d="M12 15V3" />
    </SvgBase>
  );
}

export function ExternalLinkIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M15 3h6v6" />
      <path d="M10 14 21 3" />
      <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
    </SvgBase>
  );
}

export function PanelLeftIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M9 3v18" />
    </SvgBase>
  );
}

export function XIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </SvgBase>
  );
}

export function SearchIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="11" cy="11" r="7" />
      <path d="m21 21-4.3-4.3" />
    </SvgBase>
  );
}

export function RefreshIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M3 12a9 9 0 0 1 15.5-6.3L21 8" />
      <path d="M21 3v5h-5" />
      <path d="M21 12a9 9 0 0 1-15.5 6.3L3 16" />
      <path d="M3 21v-5h5" />
    </SvgBase>
  );
}

export function TrashIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M3 6h18" />
      <path d="M8 6V4h8v2" />
      <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" />
    </SvgBase>
  );
}

export function SettingsIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z" />
    </SvgBase>
  );
}

export function ThumbUpIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M7 10v12" />
      <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
    </SvgBase>
  );
}

export function ThumbDownIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M17 14V2" />
      <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
    </SvgBase>
  );
}

export function PlusIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="M12 5v14" />
      <path d="M5 12h14" />
    </SvgBase>
  );
}

export function SendIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <path d="m22 2-7 20-4-9-9-4Z" />
      <path d="M22 2 11 13" />
    </SvgBase>
  );
}

export function StopIcon({ size = 16 }: IconProps) {
  return (
    <SvgBase size={size}>
      <rect x="6" y="6" width="12" height="12" rx="1" />
    </SvgBase>
  );
}
