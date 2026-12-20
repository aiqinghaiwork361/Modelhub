<#
  make-dict.ps1 — 生成中文环境常用的 WiFi 密码字典 pass.txt
  组合规则: 纯数字/手机号片段/常见词+数字/字母数字混合
  用法: powershell -ExecutionPolicy Bypass -File make-dict.ps1 [-Top N]
#>
param([int]$Top = 3000)

$words = @(
  'woaini','aini','nihao','mima','shanghai','beijing','shenzhen','guangzhou',
  'huawei','xiaomi','huangfei','asdasd','qweasd','iloveyou','password','admin',
  'abcdef','abcd1234','aa123456','a123456','pass','wifi','wangji','woaini521',
  'jiushi','5201314','5211314','1314520','147258','963852','741852','369258',
  'zxcvbnm','qwertyui','asdzxc','147258369','789456123','159357','159753'
)

$nums = @(
  '12345678','87654321','11112222','12344321','1234567890','11111111',
  '111111111','00000000','88888888','66666666','520520520','521521521',
  '123456789','987654321','22222222','33333333','99999999','0123456789',
  '147258369','369258147','741852963','159357456','192837465'
)

$years = 1970..2025
$dates = @('0101','0214','0308','0501','0520','0601','0910','1001','1225','0521')
$phones = @('13012345678','13112345678','13212345678','13312345678',
  '13512345678','13612345678','13712345678','13812345678','13912345678',
  '15012345678','15112345678','15212345678','15512345678','15612345678',
  '15812345678','15912345678','18612345678','18712345678','18812345678',
  '18912345678','13601947324')

$dict = [System.Collections.Generic.List[string]]::new()

# 1. 基础集
$nums, $phones | ForEach-Object { $dict.Add($_) }

# 2. 年份 + 日期 / 日期 + 年份 (生日组合)
foreach ($d in $dates) {
  foreach ($y in $years) {
    $dict.Add(('{0}{1}' -f $y, $d))
    $dict.Add(('{0}{1}' -f $d, $y))
  }
}

# 3. 常见词 + 数字后缀
foreach ($w in $words) {
  foreach ($s in $nums | Where-Object { $_.Length -le 8 }) {
    $dict.Add(('{0}{1}' -f $w, $s))
  }
  foreach ($s in @('123','1234','12345','123456','520','521','1314','888','666','000','111','258','369','147258','5201314','12345678')) {
    $dict.Add(('{0}{1}' -f $w, $s))
  }
}

# 4. 重复/键盘模式数字
foreach ($s in @('123456789','987654321','1122334455','12121212','51515151',
  '45454545','78787878','12341234','43214321','112233','1213828','5305530')) {
  $dict.Add($s)
}

# 去重、限制长度8-63(WPA要求)、截取 Top N
$final = $dict | Where-Object { $_.Length -ge 8 -and $_.Length -le 63 } |
  Select-Object -Unique | Select-Object -First $Top

$out = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'pass.txt'
Set-Content -LiteralPath $out -Value $final -Encoding ASCII
Write-Host ("字典已生成: {0}  共 {1} 条 (8-63位)" -f $out, $final.Count)
