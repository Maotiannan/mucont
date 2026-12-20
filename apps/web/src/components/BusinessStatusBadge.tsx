import { statusTone } from "@/lib/businessListFilters";

type BusinessStatusBadgeProps = {
  status: string;
  className?: string;
};

export function BusinessStatusBadge({ status, className }: BusinessStatusBadgeProps) {
  const tone = statusTone(status);
  const classes = ["businessStatusBadge", `businessStatusBadge-${tone}`, className].filter(Boolean).join(" ");
  return <span className={classes}>{status}</span>;
}
