import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FilterSelect } from "./filter-select";

afterEach(() => vi.unstubAllGlobals());

const options = [
  { value: "all", label: "All providers" },
  { value: "github", label: "GitHub" },
  { value: "upload", label: "Documents" },
];

function Harness() {
  const [value, setValue] = useState("all");
  return <><FilterSelect label="Provider" options={options} value={value} onChange={setValue} /><button>Outside</button></>;
}

describe("FilterSelect", () => {
  it("makes an applied filter individually reversible and restores trigger focus", async () => {
    const user = userEvent.setup();
    const clear = vi.fn();
    render(<FilterSelect label="Provider" options={options} value="github" onChange={vi.fn()} onClear={clear} />);
    const trigger = screen.getByRole("combobox");
    await user.click(trigger);
    await user.click(screen.getByRole("button", { name: "Clear provider filter" }));
    expect(clear).toHaveBeenCalledOnce();
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("scrolls the keyboard-highlighted option into view", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("combobox"));
    const option = screen.getByRole("option", { name: "Documents" });
    const scroll = vi.fn();
    Object.defineProperty(option, "scrollIntoView", { value: scroll, configurable: true });
    await user.keyboard("{End}");
    expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
  });
  it("shows the selected option, commits a click, and returns focus", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("combobox"));
    expect(screen.getByRole("option", { name: "All providers" })).toHaveAttribute("aria-selected", "true");
    await user.click(screen.getByRole("option", { name: "Documents" }));
    expect(screen.getByRole("combobox", { name: "Provider: Documents" })).toHaveFocus();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("supports arrow keys, Home/End and Escape without committing a pending choice", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.tab();
    await user.keyboard("{ArrowDown}{End}");
    expect(screen.getByRole("combobox")).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: "Documents" }).id);
    await user.keyboard("{Escape}");
    expect(screen.getByRole("combobox", { name: "Provider: All providers" })).toHaveFocus();
    await user.keyboard("{ArrowDown}{Home}{ArrowDown}{Enter}");
    expect(screen.getByRole("combobox", { name: "Provider: GitHub" })).toHaveFocus();
  });

  it("supports type-ahead and closes when tabbing or clicking outside", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.tab();
    await user.keyboard("doc{Enter}");
    expect(screen.getByRole("combobox", { name: "Provider: Documents" })).toHaveFocus();
    await user.click(screen.getByRole("combobox"));
    await user.tab();
    expect(screen.getByRole("button", { name: "Outside" })).toHaveFocus();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    await user.click(screen.getByRole("combobox"));
    await user.click(screen.getByRole("button", { name: "Outside" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("keeps the popup within a narrow viewport and dismisses on scrolling", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const trigger = screen.getByRole("combobox");
    vi.stubGlobal("innerWidth", 320);
    vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue({ left: 300, bottom: 100 } as DOMRect);
    await user.click(trigger);
    expect(parseFloat(screen.getByRole("listbox").style.left)).toBeLessThanOrEqual(window.innerWidth - 176);
    fireEvent.scroll(window);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });
});
