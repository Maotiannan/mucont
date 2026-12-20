type TableSkeletonRowsProps = {
  rows: number;
  columns: number;
};

type DetailSkeletonProps = {
  lines: number;
};

type GallerySkeletonCardsProps = {
  cards: number;
};

export function TableSkeletonRows({ rows, columns }: TableSkeletonRowsProps) {
  const rowCount = Math.max(1, Math.trunc(rows));
  const columnCount = Math.max(1, Math.trunc(columns));
  return (
    <>
      {Array.from({ length: rowCount }, (_, rowIndex) => (
        <tr className="businessSkeletonRow" key={`skeleton-row-${rowIndex}`} aria-hidden="true">
          {Array.from({ length: columnCount }, (_, columnIndex) => (
            <td key={`skeleton-cell-${rowIndex}-${columnIndex}`}>
              <span className="businessSkeletonBlock" />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

export function DetailSkeleton({ lines }: DetailSkeletonProps) {
  const lineCount = Math.max(1, Math.trunc(lines));
  return (
    <div className="businessDetailSkeleton" aria-hidden="true">
      {Array.from({ length: lineCount }, (_, index) => (
        <span className="businessSkeletonBlock" key={`detail-skeleton-${index}`} />
      ))}
    </div>
  );
}

export function GallerySkeletonCards({ cards }: GallerySkeletonCardsProps) {
  const cardCount = Math.max(1, Math.trunc(cards));
  return (
    <>
      {Array.from({ length: cardCount }, (_, index) => (
        <article className="productGalleryCard businessGallerySkeletonCard" key={`gallery-skeleton-${index}`} aria-hidden="true">
          <div className="productGalleryImage">
            <span className="businessSkeletonBlock" />
          </div>
          <div className="productGalleryBody">
            <span className="businessSkeletonBlock" />
            <span className="businessSkeletonBlock" />
            <span className="businessSkeletonBlock" />
          </div>
        </article>
      ))}
    </>
  );
}
