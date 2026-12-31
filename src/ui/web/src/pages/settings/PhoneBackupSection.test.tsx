import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { ApiError } from "../../api/client";
import PhoneBackupSection from "./PhoneBackupSection";

const api = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  getPhoneBackup: vi.fn(),
  setPhoneBackup: vi.fn(),
  listPhones: vi.fn(),
  removePhone: vi.fn(),
  listLibraries: vi.fn(),
}));
vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/client")>()),
  ...api,
}));

const OFF = { library_id: null, library_name: null, keep_days: 30, problem: null, https: true };
const ON = { ...OFF, library_id: "lib_1", library_name: "Phone" };
const PHONE = { phone_id: "pho_1", name: "Ada's iPhone", registered_at: "2026-12-31T12:00:00Z", has_key: true,
                last_seen_at: null, last_sent_at: null, safe: 1240, unfinished: 3, bytes: 5 };
const library = (library_id: string, name: string, more = {}) => ({
  library_id, name, root_path: `/${name}`, status: "active", is_public: false, last_scan_at: null, reader: "server", ...more,
});

beforeEach(() => {
  api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "admin", server_admin: true });
  api.getPhoneBackup.mockResolvedValue(OFF);
  api.setPhoneBackup.mockImplementation((body) => Promise.resolve({ ...ON, ...body }));
  api.listPhones.mockResolvedValue([PHONE]);
  api.removePhone.mockResolvedValue(undefined);
  api.listLibraries.mockResolvedValue([
    library("lib_1", "Phone"), library("lib_2", "Open", { is_public: true }),
    library("lib_3", "Elsewhere", { reader: "dev_1" }), library("lib_4", "Binned", { status: "trashed" }),
  ]);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><PhoneBackupSection /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("PhoneBackupSection", () => {
  it("is off until a library is chosen, of those a phone can add to", async () => {
    renderSection();
    const select = await screen.findByLabelText("Save to") as HTMLSelectElement;
    expect([...select.options].map((o) => o.text)).toEqual(["Off", "Phone"]);
    expect(screen.queryByLabelText("Delete unfinished files after")).toBeNull();
    expect(screen.queryByRole("region", { name: "Phones" })).toBeNull();
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(select, { target: { value: "lib_1" } });
    fireEvent.change(screen.getByLabelText("Delete unfinished files after"), { target: { value: "14" } });
    fireEvent.click(save);
    await screen.findByRole("region", { name: "Phones" });
    expect(api.setPhoneBackup.mock.calls[0][0]).toEqual({ library_id: "lib_1", keep_days: 14 });
  });

  it("says how each phone is doing, and asks before removing one", async () => {
    api.getPhoneBackup.mockResolvedValue(ON);
    renderSection();
    const row = await screen.findByRole("listitem", { name: "Ada's iPhone" });
    expect(within(row).getByText(`${(1240).toLocaleString()} backed up · 3 on the way`)).toBeTruthy();
    fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
    expect(api.removePhone).not.toHaveBeenCalled();
    const sure = within(row).getByRole("alertdialog");
    expect(within(sure).getByText("It stops backing up. What it sent stays.")).toBeTruthy();
    fireEvent.click(within(sure).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(api.removePhone).toHaveBeenCalledWith("pho_1"));
  });

  it("says a phone whose key ended is to be set up again, and where a first one is", async () => {
    api.getPhoneBackup.mockResolvedValue(ON);
    api.listPhones.mockResolvedValue([{ ...PHONE, has_key: false }]);
    const { unmount } = renderSection();
    expect(await screen.findByText(/Set it up again on the phone\./)).toBeTruthy();
    unmount();
    api.listPhones.mockResolvedValue([]);
    renderSection();
    expect(await screen.findByText(/None yet\./)).toBeTruthy();
  });

  it("says what keeps phones from backing up, with where to put it right", async () => {
    api.getPhoneBackup.mockResolvedValue({ ...ON, https: false, problem: "The library's drive isn't connected." });
    renderSection();
    expect(await screen.findByText("The library's drive isn't connected.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Turn it on in Network" }).getAttribute("href")).toBe("/settings/network");
  });

  it("asks nothing about HTTPS where the server can't tell, or phone backup is off", async () => {
    api.getPhoneBackup.mockResolvedValue({ ...ON, https: null });
    const { unmount } = renderSection();
    await screen.findByLabelText("Save to");
    expect(screen.queryByText(/Phones need HTTPS/)).toBeNull();
    unmount();
    api.getPhoneBackup.mockResolvedValue({ ...OFF, https: false });
    renderSection();
    await screen.findByLabelText("Save to");
    expect(screen.queryByText(/Phones need HTTPS/)).toBeNull();
  });

  it("keeps showing a chosen library that's gone, and turns off", async () => {
    api.getPhoneBackup.mockResolvedValue({ ...ON, library_id: "lib_4", library_name: null, problem: "Gone." });
    renderSection();
    const select = await screen.findByLabelText("Save to") as HTMLSelectElement;
    expect(select.selectedOptions[0].text).toBe("A library that's gone");
    fireEvent.change(select, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.setPhoneBackup.mock.calls[0][0]).toEqual({ library_id: null, keep_days: 30 }));
  });

  it("shows the server's reason when a library can't be used", async () => {
    api.setPhoneBackup.mockRejectedValue(new ApiError(422, "Lumiverb can't write to that folder.", "cannot_write_there"));
    renderSection();
    fireEvent.change(await screen.findByLabelText("Save to"), { target: { value: "lib_1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Lumiverb can't write to that folder.");
  });

  it("is a server admin's who looks after the account", async () => {
    api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "admin", server_admin: false });
    renderSection();
    expect(await screen.findByText("Only a server admin sets up phone backup.")).toBeTruthy();
    expect(api.getPhoneBackup).not.toHaveBeenCalled();
  });
});
