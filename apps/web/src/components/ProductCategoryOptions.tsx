import { useEffect, useState } from "react";
import { fetchProductCatalogCategories } from "@/lib/products";

export function ProductCategoryOptions({ base, id }: { base: string; id: string }) {
  const [names, setNames] = useState<string[]>([]);
  useEffect(() => {
    let active = true;
    fetchProductCatalogCategories({ apiBaseUrl: base })
      .then(result => { if (active) setNames(result.categories); })
      .catch(() => { if (active) setNames([]); });
    return () => { active = false; };
  }, [base]);
  return <datalist id={id}>{names.map(name => <option key={name} value={name} />)}</datalist>;
}
