import configparser
import copy
import unittest
import mag_core as m

class DHCPHostname(unittest.TestCase):
    def test_dhcp_does_not_replace_hostname(self):
        for iface in (None,'ens18'):
            with self.subTest(iface=iface):
                state=copy.deepcopy(m.DEFAULT_STATE)
                # ConfigParser cannot parse the existing multi-line Match field
                # as rendered for a default interface if interpolation is on.
                text=m.render_network(state,iface)
                config=configparser.ConfigParser(interpolation=None)
                config.read_string(text)
                self.assertEqual(config['DHCPv4']['UseHostname'],'no')
                self.assertEqual(config['DHCPv6']['UseHostname'],'no')
                self.assertNotIn('UseHostname',config['IPv6AcceptRA'])
                self.assertEqual(config['Network']['DHCP'],'ipv4')
