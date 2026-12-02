import { Badge } from "../../components/ui";

export function AutogradeStatusChip({
  status,
  score,
  maxScore,
}: {
  status?: string | null;
  score?: number | null;
  maxScore?: number | null;
}) {
  if (!status) return null;
  if (status === "queued") return <Badge tone="amber">auto: queued</Badge>;
  if (status === "running") return <Badge tone="amber">auto: grading…</Badge>;
  if (status === "error") return <Badge tone="red">auto: error</Badge>;
  if (status === "cancelled") return <Badge>auto: cancelled</Badge>;
  if (status === "done") {
    const value =
      score != null && maxScore != null ? `${score}/${maxScore}` : score != null ? String(score) : "done";
    return <Badge tone="green">auto-graded {value}</Badge>;
  }
  return <Badge>{status}</Badge>;
}
