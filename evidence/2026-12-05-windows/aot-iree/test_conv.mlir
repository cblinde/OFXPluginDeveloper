module {
  func.func @test_conv(%arg0: !torch.vtensor<[1,3,?,?],f32>) -> !torch.vtensor<[1,3,?,?],f32> attributes {torch.onnx_meta.ir_version = 8 : si64, torch.onnx_meta.opset_version = 17 : si64, torch.onnx_meta.producer_name = "ofxplugindeveloper-test-model", torch.onnx_meta.producer_version = ""} {
    %0 = torch.operator "onnx.Constant"() {torch.onnx.value = dense_resource<weights> : tensor<3x3x3x3xf32>} : () -> !torch.vtensor<[3,3,3,3],f32> 
    %1 = torch.operator "onnx.Constant"() {torch.onnx.value = dense_resource<bias> : tensor<3xf32>} : () -> !torch.vtensor<[3],f32> 
    %none = torch.constant.none
    %2 = torch.operator "onnx.Conv"(%arg0, %0, %1) {torch.onnx.group = 1 : si64, torch.onnx.kernel_shape = [3 : si64, 3 : si64], torch.onnx.pads = [1 : si64, 1 : si64, 1 : si64, 1 : si64], torch.onnx.strides = [1 : si64, 1 : si64]} : (!torch.vtensor<[1,3,?,?],f32>, !torch.vtensor<[3,3,3,3],f32>, !torch.vtensor<[3],f32>) -> !torch.vtensor<[1,3,?,?],f32> 
    return %2 : !torch.vtensor<[1,3,?,?],f32>
  }
}

{-#
  dialect_resources: {
    builtin: {
      weights: "0x0800000000000000000000BE00000000000000BE0000003F000000BE00000000000000BE00000000000000000000000000000000000000000000803D0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000BE00000000000000BE0000003F000000BE00000000000000BE0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000080BD0000000000000000000000000000000000000000000000BE00000000000000BE0000003F000000BE00000000000000BE00000000",
      bias: "0x080000000AD7233C0AD7A3BC8FC2F53C"
    }
  }
#-}

