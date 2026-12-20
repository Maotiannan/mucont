export function formatBusinessDateTime(value: string | Date | null | undefined): string {
  const source = value instanceof Date ? value : String(value ?? "").trim();
  if (!source) {
    return "—";
  }
  const parsed = value instanceof Date ? value : new Date(source);
  if (Number.isNaN(parsed.getTime())) {
    return String(source);
  }
  return [
    `${parsed.getFullYear()}/${twoDigits(parsed.getMonth() + 1)}/${twoDigits(parsed.getDate())}`,
    `${twoDigits(parsed.getHours())}:${twoDigits(parsed.getMinutes())}:${twoDigits(parsed.getSeconds())}`,
  ].join(" ");
}

function twoDigits(value: number): string {
  return String(value).padStart(2, "0");
}
