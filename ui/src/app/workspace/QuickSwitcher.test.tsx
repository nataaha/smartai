import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QuickSwitcher } from "./QuickSwitcher";

const ITEMS = [
  { id: "overview", label: "Overview", href: "#/app", group: "Workspace" },
  { id: "form:lab", label: "Lab request", href: "#/forms/lab", group: "Forms", hint: "Laboratory" },
  { id: "admin:roles", label: "Roles", href: "#/admin/roles", group: "Users & access" },
];

describe("QuickSwitcher", () => {
  it("filters as you type and goes to the highlighted entry on Enter", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<QuickSwitcher items={ITEMS} onClose={onClose} />);
    const input = screen.getByRole("textbox", { name: "Go to" });
    await user.type(input, "lbreq");
    expect(screen.getAllByRole("option")).toHaveLength(1);
    expect(screen.getByRole("option")).toHaveTextContent("Lab request");
    await user.keyboard("{Enter}");
    expect(window.location.hash).toBe("#/forms/lab");
    expect(onClose).toHaveBeenCalled();
  });

  it("moves the highlight with the arrow keys", async () => {
    const user = userEvent.setup();
    render(<QuickSwitcher items={ITEMS} onClose={vi.fn()} />);
    await user.keyboard("{ArrowDown}{ArrowDown}");
    expect(screen.getAllByRole("option")[2]).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{Enter}");
    expect(window.location.hash).toBe("#/admin/roles");
  });
});
