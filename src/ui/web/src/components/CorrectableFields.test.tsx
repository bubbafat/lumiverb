import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { CorrectableTags, CorrectableText } from "./CorrectableFields";

afterEach(cleanup);

describe("CorrectableText", () => {
  it("shows the value, and nothing to edit for someone who can't", () => {
    render(
      <CorrectableText label="Description" value="a cat on a sofa" corrected={false} canEdit={false}
        emptyText="No description yet" onSave={vi.fn()} />,
    );
    expect(screen.getByText("a cat on a sofa")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit description" })).toBeNull();
  });

  it("lets an editor correct it", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <CorrectableText label="Description" value="a cat on a sofa" corrected={false} canEdit
        emptyText="No description yet" onSave={onSave} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Edit description" }));
    const box = screen.getByLabelText("Description") as HTMLTextAreaElement;
    expect(box.value).toBe("a cat on a sofa");
    fireEvent.change(box, { target: { value: "Mittens on Grandma's sofa" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith("Mittens on Grandma's sofa"));
    await waitFor(() => expect(screen.queryByLabelText("Description")).toBeNull());
  });

  it("says a person wrote it, with no machine copy and no going back to one", () => {
    // Robert, Oct 9: edits keep only the latest.
    render(
      <CorrectableText label="Description" value="Mittens" corrected canEdit
        emptyText="No description yet" onSave={vi.fn()} />,
    );
    expect(screen.getByText("Edited")).toBeTruthy();
    expect(screen.queryByText(/The AI's/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Use the AI's/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Edit description" })).toBeTruthy();
  });

  it("says when a save fails, and keeps what was typed", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("Editor access required"));
    render(
      <CorrectableText label="Description" value="a cat" corrected={false} canEdit
        emptyText="No description yet" onSave={onSave} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Edit description" }));
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Mittens" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Couldn't save");
    expect(alert.textContent).toContain("Editor access required");
    expect((screen.getByLabelText("Description") as HTMLTextAreaElement).value).toBe("Mittens");

    // Cancelling drops the message with the edit.
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Edit description" }));
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Mittens" } });

    // Saved on a second try: the message goes.
    onSave.mockResolvedValue(undefined);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await waitFor(() => expect(screen.queryByLabelText("Description")).toBeNull());
  });

  it("an unchanged Save saves nothing: the machine's stays the machine's", async () => {
    // Review: a Save alone made the field a person's for good.
    const onSave = vi.fn();
    render(
      <CorrectableText label="Text in Image" value={null} corrected={false} canEdit emptyText="No text found" onSave={onSave} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Edit text in image" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText("Text in Image")).toBeNull());
    expect(onSave).not.toHaveBeenCalled();
  });

  it("removes what a person wrote, and says the machine writes it again", async () => {
    const onRemove = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(
      <CorrectableText label="Description" value="Mittens" corrected canEdit emptyText="No description yet"
        onSave={vi.fn()} onRemove={onRemove} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove your description (the machine writes it again)" }));
    await waitFor(() => expect(onRemove).toHaveBeenCalled());
    rerender(
      <CorrectableText label="Description" value="a cat" corrected={false} canEdit emptyText="No description yet"
        onSave={vi.fn()} onRemove={onRemove} />,
    );
    expect(screen.queryByRole("button", { name: /Remove your description/ })).toBeNull();  // only a person's
  });

  it("offers Undo after Remove, which saves what the person wrote again", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    const onRemove = vi.fn().mockResolvedValue(undefined);
    const field = (value: string | null, corrected: boolean) => (
      <CorrectableText label="Description" value={value} corrected={corrected} canEdit
        emptyText="No description yet" onSave={onSave} onRemove={onRemove} />
    );
    const { rerender } = render(field("Mittens on Grandma's sofa", true));
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }));
    expect((await screen.findByRole("status")).textContent).toBe("Removed.");
    rerender(field(null, false));  // removed at once
    expect(screen.getByText("No description yet")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith("Mittens on Grandma's sofa"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("moves the keyboard to Undo when Remove was pressed with it, and not after a mouse click", async () => {
    const field = (
      <CorrectableText label="Description" value="Mittens" corrected canEdit emptyText="No description yet"
        onSave={vi.fn()} onRemove={vi.fn().mockResolvedValue(undefined)} />
    );
    render(field);
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }));  // Enter or Space
    const taken = await screen.findByRole("button", { name: "Undo" });
    expect(document.activeElement).toBe(taken);
    cleanup();
    render(field);
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }), { detail: 1 });
    const undo = await screen.findByRole("button", { name: "Undo" });
    expect(document.activeElement).not.toBe(undo);
  });

  it("drops the offer when a person has written there again since: Undo would save over theirs", async () => {
    const onSave = vi.fn();
    const field = (value: string | null, corrected: boolean) => (
      <CorrectableText label="Description" value={value} corrected={corrected} canEdit
        emptyText="No description yet" onSave={onSave} onRemove={vi.fn().mockResolvedValue(undefined)} />
    );
    const { rerender } = render(field("Mittens", true));
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }));
    await screen.findByRole("button", { name: "Undo" });
    rerender(field("a cat on a sofa", false));  // the machine's again: Undo still puts the person's back
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    rerender(field("Mittens, the neighbours' cat", true));  // someone else wrote one
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
    expect(onSave).not.toHaveBeenCalled();
  });

  it("offers no Undo when removing failed", async () => {
    render(
      <CorrectableText label="Description" value="Mittens" corrected canEdit emptyText="No description yet"
        onSave={vi.fn()} onRemove={vi.fn().mockRejectedValue(new Error("Editor access required"))} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }));
    await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("drops the offer when the field is edited instead", async () => {
    render(
      <CorrectableText label="Description" value="Mittens" corrected canEdit emptyText="No description yet"
        onSave={vi.fn()} onRemove={vi.fn().mockResolvedValue(undefined)} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }));
    await screen.findByRole("button", { name: "Undo" });
    fireEvent.click(screen.getByRole("button", { name: "Edit description" }));
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("says why when it couldn't be put back, and keeps the offer", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("Editor access required"));
    render(
      <CorrectableText label="Description" value="Mittens" corrected canEdit emptyText="No description yet"
        onSave={onSave} onRemove={vi.fn().mockResolvedValue(undefined)} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Remove your description/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't put it back: Editor access required");
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
  });

  it("cancels without saving", () => {
    const onSave = vi.fn();
    render(<CorrectableText label="Text in Image" value="EXIT" corrected={false} canEdit emptyText="No text found" onSave={onSave} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit text in image" }));
    fireEvent.change(screen.getByLabelText("Text in Image"), { target: { value: "EXIT 9" } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByText("EXIT")).toBeTruthy();
  });
});

describe("CorrectableTags", () => {
  const renderTag = (tag: string) => <span key={tag}>{tag}</span>;

  it("lets an editor remove the AI's tags and add their own", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<CorrectableTags tags={["dog", "beach", "ocean"]} corrected={false} canEdit onSave={onSave} renderTag={renderTag} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit tags" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove ocean" }));
    const input = screen.getByLabelText("Add a tag");
    fireEvent.change(input, { target: { value: " Rex " } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.change(input, { target: { value: "dog" } }); // already there
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(["dog", "beach", "Rex"]));
  });

  it("saves a tag typed but not yet entered", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<CorrectableTags tags={["dog"]} corrected={false} canEdit onSave={onSave} renderTag={renderTag} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit tags" }));
    fireEvent.change(screen.getByLabelText("Add a tag"), { target: { value: "Rex" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(["dog", "Rex"]));
  });

  it("says when saving tags fails, and keeps the edits", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("Server error"));
    render(<CorrectableTags tags={["dog", "ocean"]} corrected={false} canEdit onSave={onSave} renderTag={renderTag} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit tags" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove ocean" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Server error");
    expect(screen.queryByRole("button", { name: "Remove ocean" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove dog" })).toBeTruthy();
  });

  it("says a person's tags are theirs, with no machine list beside them", () => {
    render(<CorrectableTags tags={["dog", "Rex"]} corrected canEdit onSave={vi.fn()} renderTag={renderTag} />);
    expect(screen.getByText("Edited")).toBeTruthy();
    expect(screen.queryByText(/The AI's/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Use the AI's/ })).toBeNull();
  });

  it("an unchanged Save of the machine's tags saves nothing", async () => {
    const onSave = vi.fn();
    render(<CorrectableTags tags={["dog", "beach"]} corrected={false} canEdit onSave={onSave} renderTag={renderTag} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit tags" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText("Add a tag")).toBeNull());
    expect(onSave).not.toHaveBeenCalled();
  });

  it("removes a person's tags (the machine tags it again)", async () => {
    const onRemove = vi.fn().mockResolvedValue(undefined);
    render(<CorrectableTags tags={["Rex"]} corrected canEdit onSave={vi.fn()} onRemove={onRemove} renderTag={renderTag} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove your tags (the machine tags it again)" }));
    await waitFor(() => expect(onRemove).toHaveBeenCalled());
  });

  it("offers Undo after removing a person's tags, which saves their list again", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    const onRemove = vi.fn().mockResolvedValue(undefined);
    const field = (tags: string[], corrected: boolean) => (
      <CorrectableTags tags={tags} corrected={corrected} canEdit onSave={onSave} onRemove={onRemove} renderTag={renderTag} />
    );
    const { rerender } = render(field(["Rex", "beach"], true));
    fireEvent.click(screen.getByRole("button", { name: "Remove your tags (the machine tags it again)" }));
    expect((await screen.findByRole("status")).textContent).toBe("Removed.");
    rerender(field([], false));  // removed at once
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(["Rex", "beach"]));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("drops the tags' offer when a person has tagged it again since", async () => {
    const field = (tags: string[], corrected: boolean) => (
      <CorrectableTags tags={tags} corrected={corrected} canEdit onSave={vi.fn()}
        onRemove={vi.fn().mockResolvedValue(undefined)} renderTag={renderTag} />
    );
    const { rerender } = render(field(["Rex"], true));
    fireEvent.click(screen.getByRole("button", { name: "Remove your tags (the machine tags it again)" }));
    await screen.findByRole("button", { name: "Undo" });
    rerender(field(["dog"], false));
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    rerender(field(["Rex", "Grandma"], true));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("offers no Undo when removing a person's tags failed", async () => {
    render(
      <CorrectableTags tags={["Rex"]} corrected canEdit onSave={vi.fn()}
        onRemove={vi.fn().mockRejectedValue(new Error("Editor access required"))} renderTag={renderTag} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove your tags (the machine tags it again)" }));
    await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("says when there are none", () => {
    render(<CorrectableTags tags={[]} corrected={false} canEdit={false} onSave={vi.fn()} renderTag={renderTag} />);
    expect(screen.getByText("No tags yet")).toBeTruthy();
  });
});
