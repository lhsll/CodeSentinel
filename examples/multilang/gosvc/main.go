package main

import (
	"fmt"
	"os"
	"os/exec"
)

func greet(name string) string {
	return "hello " + name
}

func main() {
	fmt.Println(greet("world"))
	out, err := exec.Command("sh", "-c", "echo "+os.Args[0]).Output()
	if err == nil {
		fmt.Println(string(out))
	}
}
