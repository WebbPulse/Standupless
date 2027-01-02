run "accepts_exactly_the_margin" {
  command = plan

  variables {
    environments = {
      edge  = { A = format("%03576d", 0) }
      small = { A = "x" }
    }
  }

  assert {
    condition     = output.headroom_bytes["edge"] == 512 && output.headroom_bytes["small"] == 4087
    error_message = "Headroom must be the limit less the environment's compact JSON size."
  }
}

run "refuses_one_byte_inside_the_margin" {
  command = plan

  variables {
    environments = {
      edge  = { A = format("%03577d", 0) }
      small = { A = "x" }
    }
  }

  expect_failures = [output.headroom_bytes]
}

run "counts_the_escapes_json_adds" {
  command = plan

  variables {
    environments = { quoted = { A = "[\"x\"]" } }
  }

  assert {
    condition     = output.headroom_bytes["quoted"] == 4096 - 15
    error_message = "Each quote in a value costs one more byte for its escape."
  }
}
