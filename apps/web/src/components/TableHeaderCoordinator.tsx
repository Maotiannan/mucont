"use client";

import { useEffect } from "react";
import { tableHeaderShift } from "@/lib/tableHeaderPosition";

type Header = { head: HTMLTableSectionElement; table: HTMLTableElement; clips: HTMLElement[]; shift: number };
const clippedOverflow = /^(auto|scroll|hidden|clip)$/;

/** One passive scroll listener for all tables, including dialogs and direct HTML tables.
 * Moving the original thead preserves selection, resizing, pinned cells and semantics.
 */
export function TableHeaderCoordinator() {
  useEffect(() => {
    let headers: Header[] = [];
    let obstacles: HTMLElement[] = [];
    let tableScrollers: HTMLElement[] = [];
    let frame = 0;
    let rediscover = true;
    let printing = false;
    const resize = new ResizeObserver(() => schedule());

    function discover() {
      const previous = new Map(headers.map((item) => [item.head, item]));
      tableScrollers = Array.from(document.querySelectorAll<HTMLElement>(".denseBusinessTableWrap"))
        .filter(element => /^(auto|scroll)$/.test(getComputedStyle(element).overflowX));
      resize.disconnect();
      headers = Array.from(document.querySelectorAll<HTMLTableSectionElement>("table > thead")).flatMap((head) => {
        if (head.closest('[data-table-header-sticky="off"]')) return [];
        const table = head.parentElement as HTMLTableElement;
        const clips: HTMLElement[] = [];
        for (let parent = table.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
          const style = getComputedStyle(parent);
          if (clippedOverflow.test(style.overflowY)) clips.push(parent);
        }
        head.dataset.coordinatedTableHeader = "true";
        resize.observe(table); resize.observe(head);
        clips.forEach((clip) => resize.observe(clip));
        return [{ head, table, clips, shift: previous.get(head)?.shift ?? 0 }];
      });
      // Inspect only potential containers; exclude cells, controls and sidebar navigation.
      obstacles = Array.from(document.querySelectorAll<HTMLElement>("div, header, section, aside, nav, form, [data-table-sticky-top]"))
        .filter((element) => {
          if (element.closest("table, .businessSidebar, .settingsCenterNav")) return false;
          const style = getComputedStyle(element);
          return (style.position === "sticky" || style.position === "fixed") && style.top !== "auto";
        });
      obstacles.forEach((element) => resize.observe(element));
      tableScrollers.forEach((element) => resize.observe(element));
      resize.observe(document.body);
      rediscover = false;
    }

    function update() {
      frame = 0;
      if (printing) return;
      if (rediscover) discover();
      const obstacleRects = obstacles.map((element) => ({ element, rect: element.getBoundingClientRect() }))
        .sort((a, b) => a.rect.top - b.rect.top);
      const edges = tableScrollers.map(element => {
        const { clientWidth, clientHeight, scrollLeft, scrollWidth } = element;
        return { element, height: `${clientHeight}px`, left: scrollLeft > 1,
          right: clientWidth > 0 && scrollWidth - clientWidth - scrollLeft > 1 };
      });
      // Read all geometry before applying transforms to avoid layout thrashing.
      const changes = headers.map((item) => {
        const rect = item.head.getBoundingClientRect();
        const tableRect = item.table.getBoundingClientRect();
        let top = 0;
        let bottom = window.innerHeight;
        let left = Math.max(0, tableRect.left);
        let right = Math.min(window.innerWidth, tableRect.right);
        for (const clip of item.clips) {
          const bounds = clip.getBoundingClientRect();
          top = Math.max(top, bounds.top + clip.clientTop);
          bottom = Math.min(bottom, bounds.top + clip.clientTop + clip.clientHeight);
          left = Math.max(left, bounds.left + clip.clientLeft);
          right = Math.min(right, bounds.left + clip.clientLeft + clip.clientWidth);
        }
        for (const { element, rect: obstacle } of obstacleRects) {
          if (element.contains(item.table) || item.table.contains(element)) continue;
          // Only preceding content overlapping this table's horizontal lane can obstruct it.
          if (!(element.compareDocumentPosition(item.table) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
          if (obstacle.height <= 0 || obstacle.width <= 0) continue;
          if (obstacle.left < right && obstacle.right > left && obstacle.top <= top + 1 && obstacle.bottom > top) top = obstacle.bottom;
        }
        return { item, shift: left < right ? tableHeaderShift(rect.top - item.shift, tableRect.bottom, rect.height, top, bottom) : 0 };
      });
      for (const { element, height, left, right } of edges) {
        element.toggleAttribute("data-overflow-left", left);
        element.toggleAttribute("data-overflow-right", right);
        if ((left || right) && element.style.getPropertyValue("--table-edge-height") !== height) {
          element.style.setProperty("--table-edge-height", height);
        }
      }
      for (const { item, shift } of changes) {
        if (Math.abs(item.shift - shift) < 0.1) continue;
        item.shift = shift;
        item.head.style.setProperty("--table-header-shift", `${shift}px`);
        item.head.dataset.tableHeaderFloating = shift > 0 ? "true" : "false";
      }
    }

    function schedule() { if (!frame) frame = requestAnimationFrame(update); }
    const mutations = new MutationObserver((records) => {
      if (records.some((record) => record.addedNodes.length || record.removedNodes.length)) {
        rediscover = true; schedule();
      }
    });
    const beforePrint = () => { printing = true; };
    const afterPrint = () => { printing = false; schedule(); };
    mutations.observe(document.body, { childList: true, subtree: true });
    document.addEventListener("scroll", schedule, { capture: true, passive: true });
    function onResize() {
      rediscover = true;
      schedule();
    }
    window.addEventListener("resize", onResize, { passive: true });
    window.addEventListener("beforeprint", beforePrint);
    window.addEventListener("afterprint", afterPrint);
    schedule();
    return () => {
      cancelAnimationFrame(frame); mutations.disconnect(); resize.disconnect();
      document.removeEventListener("scroll", schedule, true);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("beforeprint", beforePrint);
      window.removeEventListener("afterprint", afterPrint);
      tableScrollers.forEach(element => {
        element.removeAttribute("data-overflow-left");
        element.removeAttribute("data-overflow-right");
        element.style.removeProperty("--table-edge-height");
      });
      headers.forEach(({ head }) => {
        delete head.dataset.coordinatedTableHeader; delete head.dataset.tableHeaderFloating;
        head.style.removeProperty("--table-header-shift");
      });
    };
  }, []);
  return null;
}
