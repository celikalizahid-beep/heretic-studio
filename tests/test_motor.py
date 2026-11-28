import unittest

import motor


def _a(ad):
    return {"name": ad, "browser_download_url": "https://x/" + ad, "size": 1, "digest": "sha256:ab"}


ORNEK = [_a(n) for n in [
    "llama-b12833-bin-win-cuda-12.4-x64.zip",
    "cudart-llama-bin-win-cuda-12.4-x64.zip",
    "llama-b12833-bin-win-cuda-13.5-x64.zip",
    "cudart-llama-bin-win-cuda-13.5-x64.zip",
    "llama-b12833-bin-win-vulkan-x64.zip",
    "llama-b12833-bin-ubuntu-x64.tar.gz",
    "llama-b12833-bin-ubuntu-vulkan-x64.tar.gz",
]]


class PaketSecTest(unittest.TestCase):
    def test_paket_sec_cuda12(self):
        ad = sorted(x["name"] for x in motor.paket_sec(ORNEK, "cuda12"))
        self.assertEqual(ad, ["cudart-llama-bin-win-cuda-12.4-x64.zip",
                              "llama-b12833-bin-win-cuda-12.4-x64.zip"])

    def test_paket_sec_cuda13(self):
        ad = sorted(x["name"] for x in motor.paket_sec(ORNEK, "cuda13"))
        self.assertEqual(ad, ["cudart-llama-bin-win-cuda-13.5-x64.zip",
                              "llama-b12833-bin-win-cuda-13.5-x64.zip"])

    def test_paket_sec_vulkan(self):
        ad = [x["name"] for x in motor.paket_sec(ORNEK, "vulkan")]
        self.assertEqual(ad, ["llama-b12833-bin-win-vulkan-x64.zip"])

    def test_paket_sec_yok(self):
        linux = [x for x in ORNEK if "win" not in x["name"]]
        self.assertEqual(motor.paket_sec(linux, "cuda12"), [])
        self.assertEqual(motor.paket_sec(linux, "vulkan"), [])


if __name__ == "__main__":
    unittest.main()
