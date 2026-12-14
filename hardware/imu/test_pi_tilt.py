import io
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pi_tilt as imu


class TiltTests(unittest.TestCase):
    def test_mapping(self):
        rot = np.array([[0,-1,0],[-1,0,0],[0,0,-1]])
        poses = {}
        for name, v in {'level':[0,0,1],'nose_down':[.35,0,1],'left_down':[0,.35,1],
                        'nose_up':[-.35,0,1],'right_down':[0,-.35,1],'level_again':[0,0,1]}.items():
            poses[name] = np.r_[rot.T @ imu.unit(np.array(v)) * 9.81, .01,-.01,0.]
        ref = imu.calibration(poses)
        np.testing.assert_allclose(ref['sensor_to_body'], rot)
        self.assertGreater(ref['angles_deg']['nose_up'][1], 15)
        self.assertLess(ref['angles_deg']['right_down'][0], -15)
        poses['right_down'] = poses['left_down']
        with self.assertRaises(ValueError):
            imu.calibration(poses)

    def test_timing_and_motion(self):
        self.assertAlmostEqual(imu.interval(2**32-30000, 20000), .05)
        with self.assertRaises(ValueError):
            imu.parse('IMU,1,nan,0,0,0,0,0')
        data = [(i*50000,np.array([0.,0.,9.81,0.,0.,0.])) for i in range(45)]
        imu.stationary(data)
        with self.assertRaises(ValueError):
            imu.stationary(data[:25]+data[29:])
        data[9][1][1] = 3
        with self.assertRaises(ValueError):
            imu.stationary(data)

    def test_reader_only_queries_imu(self):
        port = Mock()
        port.readline.return_value = b'IMU,1,0,0,9.81,0,0,0\n'
        serial = Mock()
        serial.Serial.return_value = port
        serial.Serial.return_value.__enter__ = Mock(return_value=port)
        serial.Serial.return_value.__exit__ = Mock(return_value=False)
        with patch.dict(sys.modules, serial=serial), patch('subprocess.run') as check, \
             patch('select.select', side_effect=[([],[],[]),([1],[],[])]), \
             patch('time.sleep'), patch('sys.stdout',new_callable=io.StringIO) as output:
            check.return_value = Mock(returncode=1,stdout=b'',stderr=b'')
            exec(imu.READER, {})
            port.write.assert_called_once_with(b'IMU\n')
            self.assertTrue(output.getvalue().startswith('IMU,'))
            check.return_value.returncode = 0
            with self.assertRaises(SystemExit):
                exec(imu.READER, {})
            self.assertEqual(serial.Serial.call_count,1)


if __name__ == '__main__':
    unittest.main()
