"""Minimal SNMP v2c client (GET / GETNEXT) with no third-party dependencies."""
import itertools
import socket

_req_ids = itertools.count(1)

GET, GETNEXT, RESPONSE = 0xA0, 0xA1, 0xA2
NO_VALUE_TAGS = (0x80, 0x81, 0x82)  # noSuchObject, noSuchInstance, endOfMibView


class SnmpError(Exception):
    pass


def _enc_len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, value):
    return bytes([tag]) + _enc_len(len(value)) + value


def _enc_int(i):
    return i.to_bytes(max(1, (i.bit_length() + 8) // 8), "big", signed=True)


def encode_oid(oid):
    parts = [int(p) for p in oid.strip(".").split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        p >>= 7
        while p:
            chunk.append(0x80 | (p & 0x7F))
            p >>= 7
        out.extend(reversed(chunk))
    return bytes(out)


def decode_oid(data):
    parts = [data[0] // 40, data[0] % 40]
    val = 0
    for b in data[1:]:
        val = (val << 7) | (b & 0x7F)
        if not b & 0x80:
            parts.append(val)
            val = 0
    return ".".join(map(str, parts))


def build_request(community, pdu_type, req_id, oids):
    varbinds = b"".join(_tlv(0x30, _tlv(0x06, encode_oid(o)) + b"\x05\x00") for o in oids)
    pdu = _tlv(pdu_type, _tlv(0x02, _enc_int(req_id)) + _tlv(0x02, b"\x00")
               + _tlv(0x02, b"\x00") + _tlv(0x30, varbinds))
    return _tlv(0x30, _tlv(0x02, _enc_int(1)) + _tlv(0x04, community.encode()) + pdu)


def _read(buf, i):
    tag, length = buf[i], buf[i + 1]
    i += 2
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(buf[i:i + n], "big")
        i += n
    return tag, buf[i:i + length], i + length


def _decode_value(tag, data):
    if tag in NO_VALUE_TAGS or tag == 0x05:
        return None
    if tag == 0x02:
        return int.from_bytes(data, "big", signed=True)
    if tag in (0x41, 0x42, 0x43, 0x46):  # Counter32, Gauge32, TimeTicks, Counter64
        return int.from_bytes(data, "big")
    if tag == 0x06:
        return decode_oid(data)
    if tag == 0x40:
        return ".".join(map(str, data))
    return bytes(data)  # OCTET STRING and anything else


def parse_response(buf):
    """Return (request_id, error_status, [(oid, value), ...])."""
    _, msg, _ = _read(buf, 0)
    _, _, i = _read(msg, 0)          # version
    _, _, i = _read(msg, i)          # community
    tag, pdu, _ = _read(msg, i)
    if tag != RESPONSE:
        raise SnmpError("unexpected PDU type 0x%02x" % tag)
    _, rid, j = _read(pdu, 0)
    _, err, j = _read(pdu, j)
    _, _, j = _read(pdu, j)          # error index
    _, vbs, _ = _read(pdu, j)
    out, k = [], 0
    while k < len(vbs):
        _, vb, k = _read(vbs, k)
        _, oid, m = _read(vb, 0)
        vtag, vdata, _ = _read(vb, m)
        out.append((decode_oid(oid), _decode_value(vtag, vdata)))
    return int.from_bytes(rid, "big", signed=True), int.from_bytes(err, "big"), out


def request(host, oids, pdu_type=GET, community="public", timeout=1.5, retries=1, port=161):
    req_id = next(_req_ids) & 0x7FFFFFFF
    packet = build_request(community, pdu_type, req_id, oids)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        for _ in range(retries + 1):
            s.sendto(packet, (host, port))
            try:
                while True:
                    data, _ = s.recvfrom(65535)
                    rid, err, varbinds = parse_response(data)
                    if rid == req_id:
                        if err:
                            raise SnmpError("SNMP error status %d" % err)
                        return varbinds
            except socket.timeout:
                continue
    raise TimeoutError("no SNMP response from %s" % host)


def get(host, oids, **kw):
    return dict(request(host, oids, GET, **kw))


def walk(host, base, limit=32, **kw):
    """GETNEXT walk under `base`; returns [(oid, value)]."""
    out, oid, prefix = [], base, base + "."
    for _ in range(limit):
        (nxt, val), = request(host, [oid], GETNEXT, **kw)
        if not nxt.startswith(prefix) or val is None:
            break
        out.append((nxt, val))
        oid = nxt
    return out
