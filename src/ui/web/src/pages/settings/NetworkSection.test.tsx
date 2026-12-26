import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import NetworkSection from "./NetworkSection";

const fetchMock = vi.fn();
const ADDRESSES = ["http://macstudio.local:6464", "http://192.168.86.55:6464"];
const HTTPS_ADDRESSES = ["https://macstudio.local:6465", "https://192.168.86.55:6465"];
const CA_ADDRESSES = ["http://macstudio.local:6464/lumiverb-ca.crt", "http://192.168.86.55:6464/lumiverb-ca.crt"];
const FINGERPRINT = "AB:CD:EF:01";
const OURS = {
  source: "lumiverb", names: ["macstudio.local", "192.168.86.55"], expires_at: "2027-11-18T05:00:00Z",
  ca_url: "/lumiverb-ca.crt", ca_addresses: CA_ADDRESSES, ca_fingerprint: FINGERPRINT,
};
const YOURS = {
  source: "yours", names: ["photos.example.com"], expires_at: "2027-01-15T00:00:00Z",
  ca_url: null, ca_addresses: [], ca_fingerprint: null,
};
const SEEN = { at: "2026-10-17T14:02:00Z", address: "192.168.86.20" };
let role = "admin";
// The install's admin too (the server's /v1/me): an account admin may not be.
let serverAdmin = true;
let available = true;
let here = true; // on the machine itself, or another device
let otherDevices = false;
let https = false;
let plainHttp = true;
let seen: typeof SEEN | null = null;
let certificate: typeof OURS | typeof YOURS = OURS;
let refuse: { code: string; message: string } | null = null;
let refusePort: { code: string; message: string } | null = null;
let httpPort = 6464;
let httpsPort = 6465;
let refuseCertificate: { code: string; message: string } | null = null;

function error(status: number, refused: { code: string; message: string }) {
  return new Response(JSON.stringify({ error: { ...refused, details: {} } }), { status });
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/v1/me")) {
      return new Response(JSON.stringify({ email: "a@b.c", role, server_admin: role === "admin" && serverAdmin }),
                          { status: 200 });
    }
    // The server's rules (routers/system.py): HTTPS off brings plain HTTP back; plain HTTP off only once seen.
    const answer = () =>
      new Response(
        JSON.stringify({
          available, changeable_here: available && here, other_devices: available && otherDevices, https, plain_http: plainHttp,
          addresses: available ? ADDRESSES : [], https_addresses: available ? HTTPS_ADDRESSES : [],
          https_seen: https ? seen : null, certificate: available && https ? certificate : null,
          http_port: available ? httpPort : null, https_port: available ? httpsPort : null,
        }),
        { status: 200 },
      );
    if (url.endsWith("/v1/system/network/certificate")) {
      if (init?.method === "PUT") {
        if (refuseCertificate) return error(422, refuseCertificate);
        certificate = YOURS;
      } else if (init?.method === "DELETE") {
        certificate = OURS;
      }
      return answer();
    }
    if (url.endsWith("/v1/system/network")) {
      if (init?.method === "PUT") {
        if (refuse) return error(403, refuse);
        const body = JSON.parse(String(init.body));
        if (body.http_port !== undefined && refusePort) return error(422, refusePort);
        httpPort = body.http_port ?? httpPort;
        httpsPort = body.https_port ?? httpsPort;
        if (body.plain_http === false && !seen) {
          return error(409, { code: "https_not_seen", message: "No device has opened Lumiverb over HTTPS yet." });
        }
        otherDevices = body.other_devices ?? otherDevices;
        https = body.https ?? https;
        plainHttp = https ? body.plain_http ?? plainHttp : true;
      }
      return answer();
    }
    return new Response("{}", { status: 404 });
  });
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  role = "admin";
  serverAdmin = true;
  available = true;
  here = true;
  otherDevices = false;
  https = false;
  plainHttp = true;
  seen = null;
  certificate = OURS;
  refuse = null;
  refusePort = null;
  httpPort = 6464;
  httpsPort = 6465;
  refuseCertificate = null;
});

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NetworkSection />
    </QueryClientProvider>,
  );
}

function puts(path = "/v1/system/network") {
  return fetchMock.mock.calls
    .filter(([url, init]) => String(url).endsWith(path) && (init as RequestInit | undefined)?.method === "PUT")
    .map(([, init]) => JSON.parse(String((init as RequestInit).body)));
}

function deletes(path: string) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => String(url).endsWith(path) && (init as RequestInit | undefined)?.method === "DELETE",
  ).length;
}

const OTHERS = /Let other devices on my network use Lumiverb/;
const HTTPS = /Also offer an encrypted connection/;
const PLAIN = /Keep plain HTTP for other devices too/;

describe("NetworkSection", () => {
  it("starts as this Mac only, with no addresses shown", async () => {
    renderSection();
    const box = (await screen.findByLabelText(OTHERS)) as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(screen.queryByText(ADDRESSES[0])).toBeNull();
    expect(screen.queryByLabelText(HTTPS)).toBeNull();
  });

  it("lets an admin open it to other devices over plain HTTP, with nothing to set up on them", async () => {
    renderSection();
    fireEvent.click(await screen.findByLabelText(OTHERS));
    await waitFor(() => expect(puts()).toEqual([{ other_devices: true }]));
    for (const address of ADDRESSES) expect(await screen.findByText(address)).toBeTruthy();
    expect(screen.getByText(/choose Allow/)).toBeTruthy();
    expect((screen.getByLabelText(HTTPS) as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByText("Each device trusts Lumiverb once")).toBeNull();
    fireEvent.click(screen.getByLabelText(OTHERS));
    await waitFor(() => expect(puts()[1]).toEqual({ other_devices: false }));
    await waitFor(() => expect(screen.queryByText(ADDRESSES[0])).toBeNull());
  });

  it("adds HTTPS beside plain HTTP, saying how each device trusts it, with its fingerprint to compare", async () => {
    otherDevices = true;
    renderSection();
    fireEvent.click(await screen.findByLabelText(HTTPS));
    await waitFor(() => expect(puts()).toEqual([{ https: true }]));
    expect(await screen.findByText("Each device trusts Lumiverb once")).toBeTruthy();
    for (const address of [...ADDRESSES, ...HTTPS_ADDRESSES, ...CA_ADDRESSES]) expect(screen.getByText(address)).toBeTruthy();
    expect(screen.getByText(FINGERPRINT)).toBeTruthy();
    expect(screen.getByText(/Certificate Trust Settings/)).toBeTruthy();
    expect(screen.getByText("Download it here").getAttribute("href")).toBe("/lumiverb-ca.crt");
    expect(screen.getByText("No device has opened Lumiverb over HTTPS yet.")).toBeTruthy();
  });

  it("says which of this Mac's names its certificate leaves out, and what to use instead", async () => {
    // Lumiverb's authority vouches for the names the Mac had when it was made: renamed since, the new name isn't.
    otherDevices = true;
    https = true;
    certificate = { ...OURS, names: ["studio-2.local", "192.168.86.55", "localhost", "127.0.0.1"],
                    names_left_out: ["studio-2"] } as typeof OURS;
    renderSection();
    const note = await screen.findByRole("note");
    expect(note.textContent).toMatch(/doesn't name studio-2, so other devices can't use that name over HTTPS/);
    expect(note.textContent).toMatch(/Use studio-2.local, 192.168.86.55 instead/);
    cleanup();
    certificate = OURS;
    renderSection();
    await screen.findByText("Each device trusts Lumiverb once");
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("keeps plain HTTP on until a device has used HTTPS", async () => {
    otherDevices = true;
    https = true;
    renderSection();
    const plain = (await screen.findByLabelText(PLAIN)) as HTMLInputElement;
    expect(plain.checked).toBe(true);
    expect(plain.disabled).toBe(true);
    expect(screen.getByText("You can turn it off once a device has opened Lumiverb over HTTPS.")).toBeTruthy();
  });

  it("turns plain HTTP off once a device has used HTTPS, and back on", async () => {
    otherDevices = true;
    https = true;
    seen = SEEN;
    renderSection();
    expect(await screen.findByText(/A device \(192\.168\.86\.20\) opened Lumiverb over HTTPS/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText(PLAIN));
    await waitFor(() => expect(puts()).toEqual([{ plain_http: false }]));
    await waitFor(() => expect(screen.queryByText(ADDRESSES[0])).toBeNull());
    expect(screen.getByText(HTTPS_ADDRESSES[0])).toBeTruthy();
    fireEvent.click(screen.getByLabelText(PLAIN));
    await waitFor(() => expect(puts()[1]).toEqual({ plain_http: true }));
    expect(await screen.findByText(ADDRESSES[0])).toBeTruthy();
  });

  it("brings plain HTTP back when HTTPS is turned off", async () => {
    otherDevices = true;
    https = true;
    plainHttp = false;
    seen = SEEN;
    renderSection();
    await screen.findByText(HTTPS_ADDRESSES[0]);
    expect(screen.queryByText(ADDRESSES[0])).toBeNull();
    fireEvent.click(screen.getByLabelText(HTTPS));
    await waitFor(() => expect(puts()).toEqual([{ https: false }]));
    expect(await screen.findByText(ADDRESSES[0])).toBeTruthy();
    expect(screen.queryByText(HTTPS_ADDRESSES[0])).toBeNull();
  });

  it("says why when the server refuses", async () => {
    refuse = { code: "network_elsewhere", message: "Change this on the computer Lumiverb is installed on." };
    renderSection();
    fireEvent.click(await screen.findByLabelText(OTHERS));
    expect(await screen.findByText("Change this on the computer Lumiverb is installed on.")).toBeTruthy();
    expect((screen.getByLabelText(OTHERS) as HTMLInputElement).checked).toBe(false);
  });

  it("offers nothing to change on another device, and says where to", async () => {
    here = false;
    otherDevices = true;
    renderSection();
    const where = await screen.findByText(/on the computer Lumiverb is installed on/);
    expect(where.textContent).toBe("Change this, HTTPS and the ports on the computer Lumiverb is installed on, "
      + "at http://localhost:6464. Help");
    expect(screen.queryByText(/nginx may accept/)).toBeNull(); // the Mac asks there
    expect(screen.getByText("Other devices on your network can use Lumiverb.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Help" })).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Change ports" })).toBeNull();
    expect(screen.getByText(ADDRESSES[1])).toBeTruthy();
  });

  it("says a refusal under the setting it's about", async () => {
    otherDevices = true;
    refuse = { code: "port_not_usable", message: "Something else uses port 6465." };
    renderSection();
    const https = await screen.findByLabelText(HTTPS);
    fireEvent.click(https);
    const alert = await screen.findByRole("alert");
    expect(https.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText(ADDRESSES[0]).compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows others what it is, without a switch", async () => {
    role = "viewer";
    otherDevices = true;
    renderSection();
    expect(await screen.findByText("Other devices on your network can use Lumiverb.")).toBeTruthy();
    expect(screen.getByText("Only a server admin can change this.")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByText(ADDRESSES[1])).toBeTruthy();
    expect(screen.queryByText(/encrypted connection/)).toBeNull(); // HTTPS is off: nothing said of it
  });

  it("isn't changed here where Lumiverb doesn't run the web server (a server's install)", async () => {
    available = false;
    renderSection();
    expect(await screen.findByText(/set up where it's installed/)).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("lets an admin give their own certificate, saying why one can't be used", async () => {
    otherDevices = true;
    https = true;
    refuseCertificate = { code: "certificate_not_usable", message: "The key isn't the certificate's: give the key it was made with." };
    renderSection();
    fireEvent.click(await screen.findByText("Use your own certificate"));
    fireEvent.change(screen.getByLabelText("Certificate"), { target: { value: "-----BEGIN CERTIFICATE-----x" } });
    fireEvent.change(screen.getByLabelText("Private key"), { target: { value: "-----BEGIN PRIVATE KEY-----y" } });
    fireEvent.click(screen.getByText("Use it"));
    expect(await screen.findByText(/The key isn't the certificate's/)).toBeTruthy();
    refuseCertificate = null;
    fireEvent.click(screen.getByText("Use it"));
    expect(await screen.findByText(/Your certificate, for photos.example.com/)).toBeTruthy();
    expect(puts("/v1/system/network/certificate")).toEqual([
      { certificate: "-----BEGIN CERTIFICATE-----x", key: "-----BEGIN PRIVATE KEY-----y" },
      { certificate: "-----BEGIN CERTIFICATE-----x", key: "-----BEGIN PRIVATE KEY-----y" },
    ]);
    expect(screen.queryByText("Each device trusts Lumiverb once")).toBeNull();
    fireEvent.click(screen.getByText("Use Lumiverb's own certificate instead"));
    expect(await screen.findByText("Each device trusts Lumiverb once")).toBeTruthy();
    expect(deletes("/v1/system/network/certificate")).toBe(1);
  });

  it("offers no certificate choice to someone who isn't an admin", async () => {
    role = "viewer";
    otherDevices = true;
    https = true;
    renderSection();
    expect(await screen.findByText("Each device trusts Lumiverb once")).toBeTruthy();
    expect(screen.getByText("Other devices can use an encrypted connection (HTTPS) too.")).toBeTruthy();
    expect(screen.queryByText("Use your own certificate")).toBeNull();
    expect(screen.queryByLabelText(PLAIN)).toBeNull();
  });

  it("lets an admin choose its ports, and says where this Mac opens it next", async () => {
    renderSection();
    const http = (await screen.findByLabelText("HTTP")) as HTMLInputElement;
    expect(http.value).toBe("6464");
    expect((screen.getByLabelText("HTTPS") as HTMLInputElement).value).toBe("6465");
    expect((screen.getByText("Change ports") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(http, { target: { value: "8080" } });
    fireEvent.click(screen.getByText("Change ports"));
    await waitFor(() => expect(puts()).toEqual([{ http_port: 8080, https_port: 6465 }]));
    const link = await screen.findByText(/:8080\//);
    expect(link.getAttribute("href")).toMatch(/^http:\/\/localhost:8080\//);
  });

  it("says why a port can't be used", async () => {
    refusePort = { code: "port_not_usable", message: "Something else on this Mac is using port 8080: choose another for HTTP" };
    renderSection();
    fireEvent.change(await screen.findByLabelText("HTTP"), { target: { value: "8080" } });
    fireEvent.click(screen.getByText("Change ports"));
    expect(await screen.findByText(/Something else on this Mac is using port 8080/)).toBeTruthy();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows ports to admins only", async () => {
    role = "viewer";
    renderSection();
    await screen.findByText("Only the Mac Lumiverb is installed on can use it.");
    expect(screen.queryByLabelText("HTTP")).toBeNull();
  });

  it("is the server admin's to change, not an account admin's", async () => {
    serverAdmin = false;
    otherDevices = true;
    https = true;
    renderSection();
    expect(await screen.findByText("Other devices on your network can use Lumiverb.")).toBeTruthy();
    expect(screen.getByText("Only a server admin can change this.")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByLabelText("HTTP")).toBeNull();
    expect(screen.queryByText("Use your own certificate")).toBeNull();
  });

  it("says nothing of HTTPS while it's this Mac only", async () => {
    https = true;
    renderSection();
    await screen.findByLabelText(OTHERS);
    expect(screen.queryByText("Each device trusts Lumiverb once")).toBeNull();
    expect(screen.queryByLabelText(HTTPS)).toBeNull();
  });
});
