import unittest

import snmp


class SnmpCodecTest(unittest.TestCase):
    def test_oid_roundtrip(self):
        for oid in ["1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.43.11.1.1.9.1.200", "1.3.6.1.4.1.11.2.3.9999"]:
            self.assertEqual(snmp.decode_oid(snmp.encode_oid(oid)), oid)

    def test_parse_response(self):
        # Build a response by reusing the request encoder, then swap the PDU tag to RESPONSE.
        pkt = bytearray(snmp.build_request("public", snmp.GET, 42, ["1.3.6.1.2.1.1.3.0"]))
        pkt[pkt.index(snmp.GET)] = snmp.RESPONSE
        rid, err, vbs = snmp.parse_response(bytes(pkt))
        self.assertEqual((rid, err), (42, 0))
        self.assertEqual(vbs, [("1.3.6.1.2.1.1.3.0", None)])


if __name__ == "__main__":
    unittest.main()
