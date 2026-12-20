import type { FormEvent, ReactNode } from "react";

import { statusTone } from "@/lib/businessListFilters";

export type BusinessStatusOption = {
  status: string;
  label?: string;
  count?: number;
};

type BusinessListToolbarProps = {
  ariaLabel: string;
  extraFilter?: ReactNode;
  query: string;
  searchPlaceholder: string;
  statusOptions: BusinessStatusOption[];
  selectedStatuses: Set<string>;
  backendSearchActive?: boolean;
  loading?: boolean;
  searchMode?: "submit" | "live";
  onQueryChange: (query: string) => void;
  onToggleStatus: (status: string) => void;
  onSearch: () => void;
  onClear: () => void;
};

export function BusinessListToolbar({
  ariaLabel,
  extraFilter,
  query,
  searchPlaceholder,
  statusOptions,
  selectedStatuses,
  backendSearchActive = false,
  loading = false,
  searchMode = "submit",
  onQueryChange,
  onToggleStatus,
  onSearch,
  onClear,
}: BusinessListToolbarProps) {
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSearch();
  }

  const hasFilter = query.trim() || selectedStatuses.size > 0 || backendSearchActive;

  return (
    <section className="businessListToolbar" aria-label={ariaLabel}>
      <div className="businessListStatusFilters" aria-label="状态筛选">
        {statusOptions.map((option) => {
          const active = selectedStatuses.has(option.status);
          const tone = statusTone(option.status);
          return (
            <button
              key={option.status}
              aria-pressed={active}
              className={`businessStatusFilter businessStatusFilter-${tone}${active ? " businessStatusFilterActive" : ""}`}
              type="button"
              onClick={() => onToggleStatus(option.status)}
            >
              <span>{option.label ?? option.status}</span>
              {typeof option.count === "number" ? <strong>{option.count}</strong> : null}
            </button>
          );
        })}
        {extraFilter}
      </div>
      <form className="businessListSearch" role="search" onSubmit={handleSubmit}>
        <input
          aria-label="搜索"
          className="businessListSearchInput"
          placeholder={searchPlaceholder}
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
        />
        {searchMode === "submit" ? (
          <button className="secondaryButton denseTableButton" disabled={loading} type="submit">
            {loading ? "搜索中" : "搜索"}
          </button>
        ) : null}
        <button
          className="ghostButton denseTableButton"
          disabled={!hasFilter || (loading && searchMode === "submit")}
          type="button"
          onClick={onClear}
        >
          清空
        </button>
        {searchMode === "live" && loading ? <span className="businessListSearchMode">正在搜索</span> : null}
        {backendSearchActive ? <span className="businessListSearchMode">全量搜索</span> : null}
      </form>
    </section>
  );
}
