3D 页面的资源文件(由 src/export_3d.py 使用,一般不用手动改)

  three.min.js          three.js r149 引擎(离线内嵌进 HTML,所以生成的页面不用联网)
  scene_template.html   页面骨架和样式,带三个占位符
  scene_app.js          3D 场景脚本:楼层/货架/机器人模型/货梯/镜头/时间线

重新生成 3D 页面:
  cd D:\机器人工作场景\src
  python export_3d.py
