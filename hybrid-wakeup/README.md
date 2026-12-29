# iCSee local wakeup + optional cloud forwarding

Experimental independent reference from the GK7202V300 battery camera tests. This is a standalone, generalized version of the deployed HA app's wake/relay logic, not the original private camera configuration or an upstream integration change. Provisioning (the separate device configuration server and credentials) is deliberately not included. The separate alarm mirror is at https://github.com/renurios/icsee-alarm-mirror.

## What was observed

- TCP 6612 standby connections from the camera can be redirected to a local responder. The current registration tag is used to wake the camera. The M1 16-byte identifier matched the integration's serial on both tested cameras.
- Local-only redirect made the vendor app report cameras offline over mobile data. An experimental two-endpoint relay allowed a mobile-data live stream and later successfully woke a sleeping camera through the same relayed connection. Direct cloud routing also allowed the mobile-data live stream.
- On the installed local app, both cameras established cloud relays and the existing HA wake buttons sent M1WQ. Turning cloud forwarding OFF caused both cameras to re-register locally. New vendor cloud push notifications have not been verified.
- Two original IPv4 destinations were observed on TCP 6612: `8.211.25.111` and `35.156.59.235`. They are observations, not a guaranteed or exhaustive vendor list.

## Setup

1. Configure the HA app only for cameras you own. Copy this directory into the local HA Apps directory, reload the app store, and install it. Do not start it alongside another server bound to the same ports. Add the camera alias and exact 16-byte serial in private app options; do not commit real options. Set `router_peer` to the actual LAN source address of redirected traffic (typically the router when hairpin masquerading is used). The sample uses the documentation-only address range.
2. Create an HA toggle helper `input_boolean.icsee_cloud_forwarding`, default OFF. The app reads its state using the Supervisor API; invalid/unavailable state defaults to local-only. No API token is stored in this repository.
3. For local-only mode, redirect authorized camera-originated external TCP 6612 to the HA server on 6612 and use scoped hairpin source NAT if needed.
4. For hybrid mode, configure one listener entry per observed original destination, e.g. `{"listen_port":16612,"host":"8.211.25.111"}`. Add a higher-priority matching router redirect from that destination on TCP 6612 to HA port 16612, and similarly for 16613. Scope to the owner's camera IPs/MACs and only these TCP ports. Preserve the existing generic 6612 local fallback. Do not expose listeners to the Internet, broadly intercept unrelated traffic, or change alarm forwarding.
5. The same wake trigger path is used in each mode. On this standalone version create the file `/share/icsee-hybrid-wakeup/<camera_alias>` using a local HA action. On the deployed private app the pre-existing trigger paths were retained.
6. Toggling the helper closes mapped standby connections so cameras reconnect in the requested mode. Existing cloud sessions are not magically migrated and a reconnect can take a minute or more. Unknown cloud destinations and connection failures use the local fallback; cloud streaming cannot be guaranteed in such cases. Cloud forwarding controls this standby TCP relay, **not all vendor traffic**.

## Testing

`python3 -m unittest -v` runs offline loopback checks for transparent cloud traffic, local wake injection, off mode, rejection of unconfigured cameras and fallback when upstream is unavailable. The generalized packaging is not itself deployed on real hardware. A router original-destination lookup is a possible future improvement; the current reference is an explicit per-destination port mapping, not a dynamic proxy.
