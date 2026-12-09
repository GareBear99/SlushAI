PRESETS={
 "draft":{"target_triangles":300000,"texture":2048,"credits":30},
 "print_ready":{"target_triangles":2000000,"texture":8192,"credits":40},
 "print_ready_max":{"target_triangles":5000000,"texture":8192,"credits":40},
}
def get(name):
 if name not in PRESETS: raise ValueError(f"unknown preset {name}, choose {list(PRESETS)}")
 return dict(PRESETS[name])
