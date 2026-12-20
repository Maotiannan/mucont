"use client";

import { useState } from "react";
import type { InputHTMLAttributes } from "react";

import { formatColumnNumber } from "@/lib/displayPreferences";
import { useDisplayPreferences } from "./useDisplayPreferences";

type DisplayNumberInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & {
  tableKey: string;
  fieldKey: string;
  value: string;
  onValueChange: (value: string) => void;
};

// Numeric cell input that shows the operator's configured precision when idle
// and the exact stored value while editing. The raw string is always what gets
// stored, so display formatting never loses precision or alters the draft.
export function DisplayNumberInput({
  tableKey,
  fieldKey,
  value,
  onValueChange,
  onFocus,
  onBlur,
  ...rest
}: DisplayNumberInputProps) {
  const preferences = useDisplayPreferences();
  const [focused, setFocused] = useState(false);

  const display = focused ? value : formatColumnNumber(value, preferences, tableKey, fieldKey);

  return (
    <input
      {...rest}
      data-raw-value={value}
      value={display}
      onFocus={(event) => {
        setFocused(true);
        onFocus?.(event);
      }}
      onBlur={(event) => {
        setFocused(false);
        onBlur?.(event);
      }}
      onChange={(event) => onValueChange(event.target.value)}
    />
  );
}
